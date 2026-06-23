import re
from typing import Any


def split_source_lines(text: str) -> list[str]:
    return [line for line in text.splitlines() if line.strip()]


def format_numbered_source_text(lines: list[str]) -> str:
    return "\n".join(f"[L{index:03d}] {line}" for index, line in enumerate(lines, start=1))


def format_line_ref(line_numbers: list[int] | None) -> str:
    if not line_numbers:
        return ""
    if len(line_numbers) == 1:
        return f"L{line_numbers[0]:03d}"
    return f"L{line_numbers[0]:03d}-L{line_numbers[-1]:03d}"


def resolve_text_from_lines(line_numbers: list[int] | None, source_lines: list[str]) -> str | None:
    if not line_numbers or not source_lines:
        return None

    parts: list[str] = []
    for number in line_numbers:
        if 1 <= number <= len(source_lines):
            parts.append(source_lines[number - 1])
    return "\n".join(parts) if parts else None


def _normalize_text(text: str) -> str:
    return re.sub(r"\s+", " ", text.lower().strip())


def sources_match(source_text: str | None, resolved_text: str | None) -> bool:
    if not source_text or not resolved_text:
        return True

    norm_source = _normalize_text(source_text)
    norm_resolved = _normalize_text(resolved_text)
    if not norm_source or not norm_resolved:
        return True

    return norm_source in norm_resolved or norm_resolved in norm_source


def _price_tokens(price: str | None) -> list[str]:
    if not price:
        return []
    return re.findall(r"\d+(?:[.,]\d{1,2})?", str(price).replace(" ", ""))


def fuzzy_find_source_lines(
    name: str,
    price: str | None,
    source_lines: list[str],
) -> tuple[list[int], str] | tuple[None, None]:
    if not source_lines:
        return None, None

    name_norm = _normalize_text(name)
    price_tokens = _price_tokens(price)
    best_score = 0
    best_index: int | None = None

    for index, line in enumerate(source_lines, start=1):
        line_norm = _normalize_text(line)
        score = 0
        if name_norm and name_norm in line_norm:
            score += 3
        elif name_norm:
            name_words = [word for word in name_norm.split() if len(word) >= 3]
            score += sum(1 for word in name_words if word in line_norm)

        for token in price_tokens:
            if token.replace(",", ".") in line.replace(",", "."):
                score += 2

        if score > best_score:
            best_score = score
            best_index = index

    if best_index is None or best_score == 0:
        return None, None

    return [best_index], source_lines[best_index - 1]


def enrich_field_sources(
    *,
    source_lines: list[int] | None,
    source_text: str | None,
    ocr_lines: list[str],
    name_hint: str | None = None,
    price_hint: str | None = None,
) -> dict[str, Any]:
    result: dict[str, Any] = {
        "source_lines": source_lines,
        "source_text": source_text,
        "source_mismatch": False,
    }

    resolved = resolve_text_from_lines(source_lines, ocr_lines)

    if not source_text and resolved:
        result["source_text"] = resolved
        source_text = resolved

    if not source_lines and not source_text and name_hint:
        matched_lines, matched_text = fuzzy_find_source_lines(name_hint, price_hint, ocr_lines)
        if matched_lines and matched_text:
            result["source_lines"] = matched_lines
            result["source_text"] = matched_text
            source_lines = matched_lines
            source_text = matched_text
            resolved = matched_text

    if source_text:
        compare_with = resolved or resolve_text_from_lines(source_lines, ocr_lines)
        if compare_with:
            result["source_mismatch"] = not sources_match(source_text, compare_with)

    return result


def enrich_purchase_item(item: dict[str, Any], ocr_lines: list[str]) -> dict[str, Any]:
    enriched = dict(item)
    sources = enrich_field_sources(
        source_lines=item.get("source_lines"),
        source_text=item.get("source_text"),
        ocr_lines=ocr_lines,
        name_hint=str(item.get("name") or ""),
        price_hint=item.get("price"),
    )
    enriched.update(sources)
    return enriched


def enrich_receipt_extraction(
    *,
    purchase_datetime: str | None = None,
    purchase_datetime_source_lines: list[int] | None = None,
    purchase_datetime_source_text: str | None = None,
    store_name: str | None,
    store_name_source_lines: list[int] | None,
    store_name_source_text: str | None,
    purchase_items: list[dict[str, Any]],
    receipt_total: str | None,
    receipt_total_source_lines: list[int] | None,
    receipt_total_source_text: str | None,
    ocr_lines: list[str],
) -> dict[str, Any]:
    datetime_sources = enrich_field_sources(
        source_lines=purchase_datetime_source_lines,
        source_text=purchase_datetime_source_text,
        ocr_lines=ocr_lines,
        name_hint=purchase_datetime,
    )
    store_sources = enrich_field_sources(
        source_lines=store_name_source_lines,
        source_text=store_name_source_text,
        ocr_lines=ocr_lines,
        name_hint=store_name,
    )
    total_sources = enrich_field_sources(
        source_lines=receipt_total_source_lines,
        source_text=receipt_total_source_text,
        ocr_lines=ocr_lines,
        name_hint="итого",
        price_hint=receipt_total,
    )

    return {
        "purchase_datetime": purchase_datetime,
        "purchase_datetime_source_lines": datetime_sources["source_lines"],
        "purchase_datetime_source_text": datetime_sources["source_text"],
        "purchase_datetime_source_mismatch": datetime_sources["source_mismatch"],
        "store_name_source_lines": store_sources["source_lines"],
        "store_name_source_text": store_sources["source_text"],
        "store_name_source_mismatch": store_sources["source_mismatch"],
        "purchase_items": [enrich_purchase_item(item, ocr_lines) for item in purchase_items],
        "receipt_total_source_lines": total_sources["source_lines"],
        "receipt_total_source_text": total_sources["source_text"],
        "receipt_total_source_mismatch": total_sources["source_mismatch"],
    }


def format_source_citation(
    *,
    line_numbers: list[int] | None,
    source_text: str | None,
    source_mismatch: bool = False,
) -> str:
    line_ref = format_line_ref(line_numbers)
    if not line_ref and not source_text:
        return "  Источник: не указан"

    mismatch_note = " ⚠ источник не совпадает с OCR" if source_mismatch else ""
    if line_ref and source_text:
        return f"  Источник [{line_ref}]: «{source_text}»{mismatch_note}"
    if source_text:
        return f"  Источник: «{source_text}»{mismatch_note}"
    return f"  Источник [{line_ref}]{mismatch_note}"


def format_item_with_source(item: dict[str, Any]) -> str:
    parts = [f"• {item.get('name', '?')}"]
    details = []
    if item.get("quantity") is not None:
        details.append(f"qty: {item['quantity']}")
    if item.get("unit"):
        details.append(f"unit: {item['unit']}")
    if item.get("price"):
        details.append(f"price: {item['price']}")
    if details:
        parts[0] += " | " + " | ".join(details)

    parts.append(
        format_source_citation(
            line_numbers=item.get("source_lines"),
            source_text=item.get("source_text"),
            source_mismatch=bool(item.get("source_mismatch")),
        )
    )
    return "\n".join(parts)


def format_receipt_with_sources(state: dict[str, Any]) -> str:
    lines: list[str] = []

    purchase_datetime = state.get("purchase_datetime")
    if purchase_datetime:
        lines.append(f"• Дата/время: {purchase_datetime}")
        lines.append(
            format_source_citation(
                line_numbers=state.get("purchase_datetime_source_lines"),
                source_text=state.get("purchase_datetime_source_text"),
                source_mismatch=bool(state.get("purchase_datetime_source_mismatch")),
            )
        )

    store_name = state.get("store_name")
    if store_name:
        lines.append(f"• Магазин: {store_name}")
        lines.append(
            format_source_citation(
                line_numbers=state.get("store_name_source_lines"),
                source_text=state.get("store_name_source_text"),
                source_mismatch=bool(state.get("store_name_source_mismatch")),
            )
        )

    for item in state.get("purchase_items") or []:
        lines.append(format_item_with_source(item))

    receipt_total = state.get("receipt_total")
    if receipt_total:
        lines.append(f"• Итого: {receipt_total}")
        lines.append(
            format_source_citation(
                line_numbers=state.get("receipt_total_source_lines"),
                source_text=state.get("receipt_total_source_text"),
                source_mismatch=bool(state.get("receipt_total_source_mismatch")),
            )
        )

    return "\n".join(lines)


def strip_source_metadata(parts: dict[str, Any]) -> dict[str, Any]:
    cleaned = {
        "purchase_datetime": parts.get("purchase_datetime"),
        "store_name": parts.get("store_name"),
        "purchase_items": [],
        "receipt_total": parts.get("receipt_total"),
        "store_details": parts.get("store_details"),
        "additional_details": parts.get("additional_details"),
    }
    source_keys = {"source_lines", "source_text", "source_mismatch"}

    for item in parts.get("purchase_items") or []:
        cleaned["purchase_items"].append({key: value for key, value in item.items() if key not in source_keys})

    return cleaned
