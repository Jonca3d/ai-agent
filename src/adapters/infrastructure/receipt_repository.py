"""Persistence of parsed receipts into PostgreSQL via SQLAlchemy (async).

This repository is channel-agnostic: it is called by the orchestrator when the
graph finishes, so history is populated regardless of whether the request came
from the CLI or the web UI.
"""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from src.adapters.infrastructure.orm import MediaObject, Receipt, ReceiptEdit, ReceiptItem
from src.adapters.infrastructure.orm.base import session_scope
from src.adapters.infrastructure.media_storage import MediaStore
from src.core.domain.models import MessageEnvelope
from src.core.receipt_math import validate_receipt_total

_DATETIME_FORMATS = (
    "%Y-%m-%dT%H:%M:%S",
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d %H:%M",
    "%Y-%m-%d",
    "%d.%m.%Y %H:%M:%S",
    "%d.%m.%Y %H:%M",
    "%d.%m.%Y",
    "%d/%m/%Y %H:%M",
    "%d/%m/%Y",
)


def parse_purchase_datetime(value: str | None) -> datetime | None:
    if not value:
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        pass
    for fmt in _DATETIME_FORMATS:
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


class ReceiptRepository:
    """CRUD operations for parsed receipts and related media/edits."""

    def __init__(self, media_store: MediaStore | None = None):
        self.media_store = media_store or MediaStore()

    async def save_from_state(
        self,
        state: dict[str, Any],
        envelope: MessageEnvelope,
        media_metadata: dict[str, Any] | None = None,
    ) -> uuid.UUID:
        purchase_items = state.get("purchase_items") or []
        sum_validation = state.get("receipt_sum_validation") or {}
        source_text = state.get("source_text") or state.get("extracted_text") or ""
        datetime_text = state.get("purchase_datetime")

        receipt = Receipt(
            id=uuid.uuid4(),
            thread_id=envelope.thread_id,
            channel=envelope.source.channel,
            content_type=str(
                state.get("request_type") or state.get("content_type") or envelope.content_type or "text"
            ),
            status="confirmed" if purchase_items else "extracted",
            store_name=state.get("store_name"),
            purchase_datetime=parse_purchase_datetime(datetime_text),
            purchase_datetime_text=datetime_text,
            purchase_datetime_source=state.get("purchase_datetime_source"),
            receipt_total=state.get("receipt_total"),
            sum_matches=bool(sum_validation.get("matches")) if sum_validation else None,
            sum_validation=sum_validation or None,
            source_text=source_text or None,
            comment=state.get("comment") or None,
            purchase_probability=state.get("purchase_probability"),
            final_answer=state.get("final_answer"),
            edited_by_user=False,
        )

        for position, item in enumerate(purchase_items):
            receipt.items.append(self._item_from_dict(position, item))

        for media in self._media_from_metadata(media_metadata, envelope, source_text):
            receipt.media.append(media)

        async with session_scope() as session:
            session.add(receipt)
            await session.flush()
            receipt_id = receipt.id
        return receipt_id

    def _item_from_dict(self, position: int, item: dict[str, Any]) -> ReceiptItem:
        quantity = item.get("quantity")
        try:
            quantity_value = float(quantity) if quantity is not None else None
        except (TypeError, ValueError):
            quantity_value = None
        return ReceiptItem(
            id=uuid.uuid4(),
            position=position,
            raw_name=item.get("raw_name") or item.get("name"),
            name=item.get("name") or item.get("raw_name"),
            quantity=quantity_value,
            unit=item.get("unit"),
            unit_price=_as_str(item.get("unit_price")),
            price=_as_str(item.get("price")),
            expense_category_id=item.get("expense_category_id"),
            expense_category_name=item.get("expense_category_name"),
            source_lines=item.get("source_lines"),
            source_text=item.get("source_text"),
        )

    def _media_from_metadata(
        self,
        media_metadata: dict[str, Any] | None,
        envelope: MessageEnvelope,
        source_text: str,
    ) -> list[MediaObject]:
        media_objects: list[MediaObject] = []
        storage_block = (media_metadata or {}).get("media_storage") or {}
        objects = storage_block.get("objects") or []

        for obj in objects:
            if obj.get("status") == "failed":
                continue
            kind = obj.get("kind") or _kind_from_content_type(envelope.content_type)
            normalized_kind = _normalize_kind(kind)
            media_objects.append(
                MediaObject(
                    id=uuid.uuid4(),
                    kind=normalized_kind,
                    mime_type=obj.get("content_type"),
                    filename=obj.get("filename"),
                    storage=obj.get("storage"),
                    bucket=obj.get("bucket") or None,
                    object_key=obj.get("object_key") or None,
                    local_path=obj.get("local_path"),
                    size_bytes=obj.get("size_bytes"),
                    ocr_text=source_text if normalized_kind == "image" else None,
                    transcript=source_text if normalized_kind == "audio" else None,
                    html_content=(envelope.metadata or {}).get("email_html")
                    if normalized_kind == "email_html"
                    else None,
                )
            )

        if not media_objects and envelope.content_type in {"image", "audio"}:
            media_objects.extend(
                self._media_from_discovered_files(envelope, source_text, envelope.content_type)
            )

        if not media_objects and (envelope.metadata or {}).get("email_html"):
            media_objects.append(
                MediaObject(
                    id=uuid.uuid4(),
                    kind="email_html",
                    mime_type="text/html",
                    filename="email.html",
                    storage="local",
                    html_content=envelope.metadata["email_html"],
                )
            )
        return media_objects

    def _media_from_discovered_files(
        self,
        envelope: MessageEnvelope,
        source_text: str,
        content_type: str,
    ) -> list[MediaObject]:
        discovered = self.media_store.discover_local_by_thread_id(envelope.thread_id)
        media_objects: list[MediaObject] = []
        for obj in discovered:
            if obj.get("kind") != content_type:
                continue
            media_objects.append(
                MediaObject(
                    id=uuid.uuid4(),
                    kind=obj["kind"],
                    mime_type=obj.get("content_type"),
                    filename=obj.get("filename"),
                    storage=obj.get("storage"),
                    bucket=obj.get("bucket") or None,
                    object_key=obj.get("object_key") or None,
                    local_path=obj.get("local_path"),
                    size_bytes=obj.get("size_bytes"),
                    ocr_text=source_text if obj["kind"] == "image" else None,
                    transcript=source_text if obj["kind"] == "audio" else None,
                )
            )
        return media_objects

    async def get_original_media_bytes(self, receipt_id: uuid.UUID) -> tuple[bytes, str] | None:
        """Return original bytes for image/audio receipts (DB row or on-disk fallback)."""
        receipt = await self.get(receipt_id)
        if receipt is None:
            return None

        for media in receipt.media:
            if media.kind not in {"image", "audio"}:
                continue
            try:
                data = self.media_store.fetch_bytes(media)
                return data, media.mime_type or "application/octet-stream"
            except Exception:
                continue

        discovered = self._media_from_discovered_files(
            MessageEnvelope(
                thread_id=receipt.thread_id,
                payload="",
                source=SourceContext(channel=receipt.channel, client_id=""),
                content_type=receipt.content_type,
            ),
            receipt.source_text or "",
            receipt.content_type,
        )
        if not discovered:
            return None
        media = discovered[0]
        try:
            data = self.media_store.fetch_bytes(media)
            return data, media.mime_type or "application/octet-stream"
        except Exception:
            return None

    async def list(self, limit: int = 50, offset: int = 0) -> list[Receipt]:
        async with session_scope() as session:
            result = await session.execute(
                select(Receipt)
                .options(selectinload(Receipt.items), selectinload(Receipt.media))
                .order_by(Receipt.created_at.desc())
                .limit(limit)
                .offset(offset)
            )
            return list(result.scalars().all())

    async def get(self, receipt_id: uuid.UUID) -> Receipt | None:
        async with session_scope() as session:
            result = await session.execute(
                select(Receipt)
                .options(
                    selectinload(Receipt.items),
                    selectinload(Receipt.media),
                    selectinload(Receipt.edits),
                )
                .where(Receipt.id == receipt_id)
            )
            return result.scalar_one_or_none()

    async def get_media(self, media_id: uuid.UUID) -> MediaObject | None:
        async with session_scope() as session:
            result = await session.execute(select(MediaObject).where(MediaObject.id == media_id))
            return result.scalar_one_or_none()

    async def update_receipt(self, receipt_id: uuid.UUID, changes: dict[str, Any]) -> Receipt | None:
        """Update receipt-level fields (store_name, purchase_datetime) with audit."""
        async with session_scope() as session:
            receipt = await session.get(
                Receipt, receipt_id, options=[selectinload(Receipt.items)]
            )
            if receipt is None:
                return None

            if "store_name" in changes:
                self._record_edit(session, receipt_id, None, "store_name", receipt.store_name, changes["store_name"])
                receipt.store_name = changes["store_name"]

            if "purchase_datetime" in changes:
                new_text = changes["purchase_datetime"]
                self._record_edit(
                    session, receipt_id, None, "purchase_datetime", receipt.purchase_datetime_text, new_text
                )
                receipt.purchase_datetime_text = new_text
                receipt.purchase_datetime = parse_purchase_datetime(new_text)
                receipt.purchase_datetime_source = "manual_edit"

            receipt.edited_by_user = True
            await session.flush()
            return await self._reload(session, receipt_id)

    async def update_item(self, receipt_id: uuid.UUID, item_id: uuid.UUID, changes: dict[str, Any]) -> Receipt | None:
        """Update a single item and recompute sum validation for the receipt."""
        async with session_scope() as session:
            receipt = await session.get(
                Receipt, receipt_id, options=[selectinload(Receipt.items)]
            )
            if receipt is None:
                return None

            target = next((item for item in receipt.items if item.id == item_id), None)
            if target is None:
                return None

            for field in ("raw_name", "name", "unit", "unit_price", "price",
                          "expense_category_id", "expense_category_name"):
                if field in changes:
                    old = getattr(target, field)
                    new = changes[field]
                    self._record_edit(session, receipt_id, item_id, field, _as_str(old), _as_str(new))
                    setattr(target, field, new)

            if "quantity" in changes:
                try:
                    new_qty = float(changes["quantity"]) if changes["quantity"] is not None else None
                except (TypeError, ValueError):
                    new_qty = None
                self._record_edit(session, receipt_id, item_id, "quantity", _as_str(target.quantity), _as_str(new_qty))
                target.quantity = new_qty

            self._recompute_sum(receipt)
            receipt.edited_by_user = True
            await session.flush()
            return await self._reload(session, receipt_id)

    def _recompute_sum(self, receipt: Receipt) -> None:
        items = [{"name": item.name, "price": item.price} for item in receipt.items]
        validation = validate_receipt_total(items, receipt.receipt_total)
        receipt.sum_matches = bool(validation.get("matches"))
        receipt.sum_validation = validation

    def _record_edit(self, session, receipt_id, item_id, field, old_value, new_value) -> None:
        session.add(
            ReceiptEdit(
                id=uuid.uuid4(),
                receipt_id=receipt_id,
                item_id=item_id,
                field=field,
                old_value=_as_str(old_value),
                new_value=_as_str(new_value),
            )
        )

    async def _reload(self, session, receipt_id: uuid.UUID) -> Receipt | None:
        result = await session.execute(
            select(Receipt)
            .options(selectinload(Receipt.items), selectinload(Receipt.media))
            .where(Receipt.id == receipt_id)
        )
        return result.scalar_one_or_none()


def _as_str(value: Any) -> str | None:
    if value is None:
        return None
    return str(value)


def _normalize_kind(kind: str | None) -> str:
    if kind in {"image", "audio", "email_html"}:
        return kind
    return "image"


def _kind_from_content_type(content_type: str | None) -> str:
    if content_type == "audio":
        return "audio"
    if content_type == "image":
        return "image"
    return "image"
