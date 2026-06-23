"""Pydantic request/response models and ORM serializers for the web REST API."""

from typing import Any

from pydantic import BaseModel

from src.adapters.infrastructure.orm import MediaObject, Receipt, ReceiptItem


class ReceiptPatch(BaseModel):
    store_name: str | None = None
    purchase_datetime: str | None = None


class ReceiptItemPatch(BaseModel):
    raw_name: str | None = None
    name: str | None = None
    quantity: float | None = None
    unit: str | None = None
    unit_price: str | None = None
    price: str | None = None
    expense_category_id: str | None = None
    expense_category_name: str | None = None


def serialize_item(item: ReceiptItem) -> dict[str, Any]:
    return {
        "id": str(item.id),
        "position": item.position,
        "raw_name": item.raw_name,
        "name": item.name,
        "quantity": item.quantity,
        "unit": item.unit,
        "unit_price": item.unit_price,
        "price": item.price,
        "expense_category_id": item.expense_category_id,
        "expense_category_name": item.expense_category_name,
        "source_lines": item.source_lines,
        "source_text": item.source_text,
    }


def serialize_media(media: MediaObject) -> dict[str, Any]:
    return {
        "id": str(media.id),
        "kind": media.kind,
        "mime_type": media.mime_type,
        "filename": media.filename,
        "storage": media.storage,
        "size_bytes": media.size_bytes,
        "ocr_text": media.ocr_text,
        "transcript": media.transcript,
        "has_html": bool(media.html_content),
        "url": f"/api/media/{media.id}",
    }


def serialize_receipt_summary(receipt: Receipt) -> dict[str, Any]:
    return {
        "id": str(receipt.id),
        "channel": receipt.channel,
        "content_type": receipt.content_type,
        "status": receipt.status,
        "store_name": receipt.store_name,
        "purchase_datetime": receipt.purchase_datetime_text,
        "receipt_total": receipt.receipt_total,
        "sum_matches": receipt.sum_matches,
        "items_count": len(receipt.items),
        "edited_by_user": receipt.edited_by_user,
        "created_at": receipt.created_at.isoformat() if receipt.created_at else None,
    }


def serialize_receipt(receipt: Receipt) -> dict[str, Any]:
    data = serialize_receipt_summary(receipt)
    data.update(
        {
            "purchase_datetime_source": receipt.purchase_datetime_source,
            "sum_validation": receipt.sum_validation,
            "source_text": receipt.source_text,
            "comment": receipt.comment,
            "purchase_probability": receipt.purchase_probability,
            "final_answer": receipt.final_answer,
            "items": [serialize_item(item) for item in receipt.items],
            "media": [serialize_media(media) for media in receipt.media],
        }
    )
    return data
