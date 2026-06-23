"""FastAPI application exposing the receipt agent over the web channel.

Hosts:
- ``/ws`` WebSocket for chat, realtime stage timeline and HITL.
- ``/api/...`` REST endpoints for history, media streaming and manual edits.
- the built React SPA (``web/dist``) as static files.

The orchestrator and dispatcher run as background tasks inside the app lifespan
so the whole pipeline lives in a single process (same broker as the CLI app).
"""

import asyncio
import sys
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

# Psycopg (async) cannot run on Windows' default ProactorEventLoop, which uvicorn
# selects by default. Force the selector policy before any loop is created so the
# PostgreSQL connection pool works when launched via `uvicorn ...:app` too.
if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from config.settings import settings
from src.adapters.channels.web.gateway import WebSocketGateway
from src.adapters.channels.web.schemas import (
    ReceiptItemPatch,
    ReceiptPatch,
    serialize_receipt,
    serialize_receipt_summary,
)
from src.adapters.dispatcher.router import Dispatcher
from src.adapters.infrastructure.broker import InMemoryBroker
from src.adapters.infrastructure.media_storage import MediaStore
from src.adapters.infrastructure.receipt_repository import ReceiptRepository
from src.core.expense_categories import categories_for_prompt
from src.core.product_name_aliases import ProductNameAliasStore
from src.core.services.orchestrator import Orchestrator

SPA_DIST = Path(__file__).resolve().parents[4] / "web" / "dist"


@asynccontextmanager
async def lifespan(app: FastAPI):
    broker = InMemoryBroker()
    gateway = WebSocketGateway(broker)
    orchestrator = Orchestrator(broker)
    dispatcher = Dispatcher(broker, cli_server=None, web_gateway=gateway)

    pool = await orchestrator.initialize()

    app.state.broker = broker
    app.state.gateway = gateway
    app.state.orchestrator = orchestrator
    app.state.repository = ReceiptRepository()
    app.state.media_store = MediaStore()
    app.state.alias_store = ProductNameAliasStore()

    tasks = [
        asyncio.create_task(orchestrator.run(), name="orchestrator"),
        asyncio.create_task(dispatcher.run(), name="dispatcher"),
    ]
    print("[Web] FastAPI lifespan started: orchestrator + dispatcher running.")
    try:
        yield
    finally:
        for task in tasks:
            task.cancel()
        for task in tasks:
            try:
                await task
            except asyncio.CancelledError:
                pass
        if pool is not None:
            await pool.close()
        print("[Web] FastAPI lifespan stopped.")


app = FastAPI(title="Receipt Agent Web UI", lifespan=lifespan)


@app.get("/api/health")
async def health() -> dict:
    return {"status": "ok"}


@app.get("/api/categories")
async def get_categories() -> list[dict]:
    return [{"id": c["id"], "name": c["name"]} for c in categories_for_prompt()]


@app.get("/api/receipts")
async def list_receipts(limit: int = 50, offset: int = 0) -> JSONResponse:
    repository: ReceiptRepository = app.state.repository
    receipts = await repository.list(limit=limit, offset=offset)
    return JSONResponse([serialize_receipt_summary(r) for r in receipts])


@app.get("/api/receipts/{receipt_id}")
async def get_receipt(receipt_id: str) -> JSONResponse:
    repository: ReceiptRepository = app.state.repository
    receipt = await repository.get(_as_uuid(receipt_id))
    if receipt is None:
        raise HTTPException(status_code=404, detail="Receipt not found")
    payload = serialize_receipt(receipt)
    if not payload["media"] and payload["content_type"] in {"image", "audio"}:
        payload["media"] = [
            {
                "id": None,
                "kind": payload["content_type"],
                "mime_type": None,
                "filename": None,
                "storage": "local",
                "size_bytes": None,
                "ocr_text": payload.get("source_text"),
                "transcript": payload.get("source_text") if payload["content_type"] == "audio" else None,
                "has_html": False,
                "url": f"/api/receipts/{receipt_id}/original",
                "fallback": True,
            }
        ]
    return JSONResponse(payload)


@app.get("/api/receipts/{receipt_id}/original")
async def get_receipt_original(receipt_id: str) -> Response:
    repository: ReceiptRepository = app.state.repository
    result = await repository.get_original_media_bytes(_as_uuid(receipt_id))
    if result is None:
        raise HTTPException(status_code=404, detail="Original media not found")
    data, mime_type = result
    return Response(content=data, media_type=mime_type)


@app.get("/api/media/{media_id}")
async def get_media(media_id: str) -> Response:
    repository: ReceiptRepository = app.state.repository
    media_store: MediaStore = app.state.media_store
    media = await repository.get_media(_as_uuid(media_id))
    if media is None:
        raise HTTPException(status_code=404, detail="Media not found")

    if media.kind == "email_html" or (media.html_content and not media.object_key and not media.local_path):
        return HTMLResponse(content=media.html_content or "", status_code=200)

    try:
        data = await asyncio.to_thread(media_store.fetch_bytes, media)
    except Exception as exc:
        raise HTTPException(status_code=404, detail=f"Media payload unavailable: {exc}") from exc
    return Response(content=data, media_type=media.mime_type or "application/octet-stream")


@app.patch("/api/receipts/{receipt_id}")
async def patch_receipt(receipt_id: str, patch: ReceiptPatch) -> JSONResponse:
    repository: ReceiptRepository = app.state.repository
    changes = patch.model_dump(exclude_unset=True)
    if not changes:
        raise HTTPException(status_code=400, detail="No fields to update")
    receipt = await repository.update_receipt(_as_uuid(receipt_id), changes)
    if receipt is None:
        raise HTTPException(status_code=404, detail="Receipt not found")
    return JSONResponse(serialize_receipt(receipt))


@app.patch("/api/receipts/{receipt_id}/items/{item_id}")
async def patch_receipt_item(receipt_id: str, item_id: str, patch: ReceiptItemPatch) -> JSONResponse:
    repository: ReceiptRepository = app.state.repository
    changes = patch.model_dump(exclude_unset=True)
    if not changes:
        raise HTTPException(status_code=400, detail="No fields to update")

    receipt_uuid = _as_uuid(receipt_id)
    item_uuid = _as_uuid(item_id)

    previous = await repository.get(receipt_uuid)
    previous_item = None
    if previous is not None:
        previous_item = next((i for i in previous.items if i.id == item_uuid), None)

    receipt = await repository.update_item(receipt_uuid, item_uuid, changes)
    if receipt is None:
        raise HTTPException(status_code=404, detail="Receipt or item not found")

    await _maybe_learn_alias(app, previous_item, changes)
    return JSONResponse(serialize_receipt(receipt))


@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket) -> None:
    gateway: WebSocketGateway = app.state.gateway
    client_id = await gateway.connect(websocket)
    try:
        while True:
            payload = await websocket.receive_json()
            await gateway.handle_message(client_id, payload)
    except WebSocketDisconnect:
        gateway.disconnect(client_id)
    except Exception as exc:
        print(f"[Web] WebSocket error for {client_id}: {type(exc).__name__}: {exc}")
        gateway.disconnect(client_id)


async def _maybe_learn_alias(app: FastAPI, previous_item, changes: dict) -> None:
    """Teach Qdrant a product-name alias when the user corrects an item name."""
    if "name" not in changes or previous_item is None:
        return
    new_name = (changes.get("name") or "").strip()
    raw_name = (changes.get("raw_name") or previous_item.raw_name or previous_item.name or "").strip()
    if not new_name or not raw_name or new_name == raw_name:
        return
    alias_store: ProductNameAliasStore = app.state.alias_store
    try:
        await alias_store.save(
            raw_name,
            new_name,
            issue_types=["manual_correction"],
            confirmed_by_user=True,
        )
        print(f"[Web] Learned alias: '{raw_name}' -> '{new_name}'")
    except Exception as exc:
        print(f"[Web] Alias learning skipped: {type(exc).__name__}: {exc}")


def _as_uuid(value: str) -> uuid.UUID:
    try:
        return uuid.UUID(value)
    except (ValueError, AttributeError) as exc:
        raise HTTPException(status_code=400, detail="Invalid id") from exc


if SPA_DIST.exists():
    app.mount("/", StaticFiles(directory=str(SPA_DIST), html=True), name="spa")
else:
    @app.get("/")
    async def spa_placeholder() -> HTMLResponse:
        return HTMLResponse(
            "<h1>Receipt Agent Web UI</h1>"
            "<p>Фронтенд ещё не собран. Выполните <code>cd web &amp;&amp; npm install &amp;&amp; npm run build</code> "
            "или запустите dev-сервер <code>npm run dev</code>.</p>"
        )
