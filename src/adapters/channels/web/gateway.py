"""WebSocket gateway for the web channel.

Mirrors :class:`CLISocketServer` but speaks WebSocket JSON frames. Each browser
connection owns a session (thread_id + HITL state). Inbound frames are parsed
into :class:`MessageEnvelope` (channel="web") and published to the broker;
outbound events (stage/hitl/final/debug) are forwarded back to the right socket.
"""

import base64
import re
import uuid
from dataclasses import dataclass, field
from typing import Optional

from fastapi import WebSocket

from src.adapters.infrastructure.broker import InMemoryBroker
from src.core.domain.models import ContentType, MediaAttachment, MessageEnvelope, SourceContext


@dataclass
class WebSession:
    thread_id: str
    websocket: WebSocket
    current_hitl_id: Optional[str] = None
    is_processing: bool = False
    metadata: dict = field(default_factory=dict)


_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"[ \t]+")


def html_to_text(html: str) -> str:
    """Very small HTML-to-text conversion for email receipts."""
    text = re.sub(r"(?is)<(script|style).*?>.*?</\1>", " ", html)
    text = re.sub(r"(?i)<br\s*/?>", "\n", text)
    text = re.sub(r"(?i)</(p|div|tr|li|h[1-6])>", "\n", text)
    text = _TAG_RE.sub(" ", text)
    text = text.replace("&nbsp;", " ").replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">")
    lines = [_WS_RE.sub(" ", line).strip() for line in text.splitlines()]
    return "\n".join(line for line in lines if line)


class WebSocketGateway:
    """Manages browser WebSocket sessions for the receipt agent."""

    def __init__(self, broker: InMemoryBroker):
        self.broker = broker
        self.sessions: dict[str, WebSession] = {}

    async def connect(self, websocket: WebSocket) -> str:
        await websocket.accept()
        client_id = str(uuid.uuid4())
        session = WebSession(thread_id=str(uuid.uuid4()), websocket=websocket)
        self.sessions[client_id] = session
        await self._send(client_id, {"event": "ready", "client_id": client_id, "thread_id": session.thread_id})
        print(f"[Web] Client connected: client_id={client_id}, thread_id={session.thread_id}")
        return client_id

    def disconnect(self, client_id: str) -> None:
        self.sessions.pop(client_id, None)
        print(f"[Web] Client disconnected: client_id={client_id}")

    async def handle_message(self, client_id: str, payload: dict) -> None:
        session = self.sessions.get(client_id)
        if session is None:
            return

        try:
            parsed = self._parse_message(payload)
        except ValueError as exc:
            await self._send(client_id, {"event": "error", "message": str(exc)})
            return

        if not parsed["payload"] and not parsed["attachments"]:
            return

        if session.is_processing:
            await self._send(
                client_id,
                {"event": "error", "message": "Подождите, предыдущий запрос ещё в обработке."},
            )
            return

        is_resume = session.current_hitl_id is not None
        hitl_id = session.current_hitl_id
        if is_resume:
            session.current_hitl_id = None

        session.is_processing = True
        envelope = MessageEnvelope(
            thread_id=session.thread_id,
            payload=parsed["payload"],
            source=SourceContext(channel="web", client_id=client_id),
            content_type=parsed["content_type"],
            attachments=parsed["attachments"],
            metadata=parsed["metadata"],
            is_resume=is_resume,
            hitl_session_id=hitl_id if is_resume else None,
        )
        try:
            await self.broker.publish_input(envelope)
            await self._send(client_id, {"event": "accepted", "content_type": parsed["content_type"]})
        except Exception:
            session.is_processing = False
            if is_resume:
                session.current_hitl_id = hitl_id
            raise

    def _parse_message(self, payload: dict) -> dict:
        if not isinstance(payload, dict):
            raise ValueError("Ожидался JSON-объект.")

        content_type = str(payload.get("type", payload.get("content_type", "text"))).strip().lower()
        hitl_session_id = payload.get("hitl_session_id")
        if hitl_session_id is not None:
            hitl_session_id = str(hitl_session_id).strip() or None
        metadata: dict = {}

        if content_type == "email":
            html = str(payload.get("html", "")).strip()
            if not html:
                raise ValueError("Для type=email нужно передать html.")
            metadata["email_html"] = html
            return {
                "payload": html_to_text(html) or "(пустой email)",
                "content_type": "text",
                "attachments": [],
                "metadata": metadata,
                "hitl_session_id": hitl_session_id,
            }

        if content_type == "text":
            return {
                "payload": str(payload.get("text", payload.get("message", ""))).strip(),
                "content_type": "text",
                "attachments": [],
                "metadata": metadata,
                "hitl_session_id": hitl_session_id,
            }

        if content_type in {"image", "audio"}:
            attachment = self._parse_attachment(payload, content_type)
            comment = str(payload.get("comment", payload.get("text", payload.get("message", "")))).strip()
            return {
                "payload": comment,
                "content_type": content_type,
                "attachments": [attachment],
                "metadata": metadata,
                "hitl_session_id": hitl_session_id,
            }

        raise ValueError("type должен быть text, image, audio или email.")

    def _parse_attachment(self, payload: dict, kind: ContentType) -> MediaAttachment:
        default_mime = "image/jpeg" if kind == "image" else "audio/webm"
        data_keys = (
            ("image_base64", "data_base64", "data")
            if kind == "image"
            else ("audio_base64", "data_base64", "data")
        )
        data_base64 = next((payload.get(key) for key in data_keys if payload.get(key)), None)
        if not isinstance(data_base64, str) or not data_base64.strip():
            raise ValueError(f"Для type={kind} нужно передать base64 данные.")

        normalized = data_base64.strip()
        if normalized.startswith("data:") and "," in normalized:
            normalized = normalized.split(",", 1)[1]
        try:
            base64.b64decode(normalized, validate=True)
        except Exception as exc:
            raise ValueError("Некорректные base64 данные вложения.") from exc

        return MediaAttachment(
            kind=kind,
            data_base64=normalized,
            mime_type=str(payload.get("mime_type", default_mime)).strip() or default_mime,
            filename=str(payload["filename"]).strip() if payload.get("filename") else None,
        )

    async def send_output_to_client(self, envelope: MessageEnvelope) -> None:
        client_id = envelope.source.client_id
        session = self.sessions.get(client_id)
        if session is None:
            return

        event = envelope.metadata.get("event")
        if event == "stage":
            await self._send(client_id, {"event": "stage", "stage": envelope.metadata.get("stage", {})})
            return
        if event == "debug":
            await self._send(client_id, {"event": "debug", "debug": envelope.metadata.get("debug", {})})
            return

        if envelope.reset_thread:
            await self._send(
                client_id,
                {
                    "event": "final",
                    "message": envelope.payload,
                    "receipt_id": envelope.metadata.get("receipt_id"),
                },
            )
            return

        await self._send(
            client_id,
            {
                "event": "hitl",
                "message": envelope.payload,
                "hitl_session_id": envelope.hitl_session_id,
            },
        )

    async def set_hitl_waiting(self, client_id: str, hitl_session_id: Optional[str]) -> None:
        session = self.sessions.get(client_id)
        if session is not None:
            session.current_hitl_id = hitl_session_id
            session.is_processing = False
            print(f"[Web] Client {client_id} waiting for HITL {hitl_session_id}")

    async def reset_session(self, client_id: str) -> None:
        session = self.sessions.get(client_id)
        if session is not None:
            session.thread_id = str(uuid.uuid4())
            session.current_hitl_id = None
            session.is_processing = False
            await self._send(client_id, {"event": "session_reset", "thread_id": session.thread_id})
            print(f"[Web] Session reset for client {client_id}, new thread_id={session.thread_id}")

    async def _send(self, client_id: str, message: dict) -> None:
        session = self.sessions.get(client_id)
        if session is None:
            return
        try:
            await session.websocket.send_json(message)
        except Exception as exc:
            print(f"[Web] Failed to send to client {client_id}: {type(exc).__name__}: {exc}")
