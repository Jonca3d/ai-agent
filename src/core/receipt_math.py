import re
from decimal import Decimal, InvalidOperation
from typing import Any


def validate_receipt_total(purchase_items: list[dict[str, Any]], receipt_total: str | None) -> dict[str, Any]:
    """Validate that item line prices sum to the receipt total."""
    expected_total = _parse_decimal(receipt_total)
    item_prices = []
    skipped_items = []

    for item in purchase_items:
        price = _parse_decimal(item.get("price"))
        if price is None:
            skipped_items.append(item.get("name") or item)
            continue
        item_prices.append(price)

    calculated_total = sum(item_prices, Decimal("0"))
    difference = None if expected_total is None else calculated_total - expected_total
    matches = expected_total is not None and abs(difference or Decimal("0")) <= Decimal("0.02")

    return {
        "matches": matches,
        "calculated_total": _format_decimal(calculated_total),
        "receipt_total": _format_decimal(expected_total) if expected_total is not None else None,
        "difference": _format_decimal(difference) if difference is not None else None,
        "priced_items_count": len(item_prices),
        "skipped_items_count": len(skipped_items),
        "skipped_items": skipped_items[:20],
    }


def _parse_decimal(value: Any) -> Decimal | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None

    matches = re.findall(r"-?\d+(?:[.,]\d{1,2})?", text.replace(" ", ""))
    if not matches:
        return None

    try:
        return Decimal(matches[-1].replace(",", "."))
    except InvalidOperation:
        return None


def _format_decimal(value: Decimal) -> str:
    return str(value.quantize(Decimal("0.01")))
