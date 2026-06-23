import json
import re
from typing import Any

from src.core.receipt_math import validate_receipt_total
from src.core.receipt_patterns import extract_merchant_inn
from src.core.receipt_sources import (
    enrich_receipt_extraction,
    format_numbered_source_text,
    format_receipt_with_sources,
    split_source_lines,
    strip_source_metadata,
)

from ..state import AgentState
from .constants import PURCHASE_CONFIDENCE_THRESHOLD
from .models import (
    HitlFeedbackParseResult,
    HitlFeedbackTaskType,
    InitialPurchaseAnalysis,
    ReceiptParts,
    ReceiptStructure,
)


def preview_text(text: str, limit: int = 600) -> str:
    text = str(text)
    return text if len(text) <= limit else text[:limit] + "...[truncated]"


def attachment_debug_info(attachment) -> dict:
    return {
        "kind": attachment.kind,
        "mime_type": attachment.mime_type,
        "filename": attachment.filename,
        "base64_length": len(attachment.data_base64),
    }


def extract_json_object(text: str) -> dict:
    try:
        value = json.loads(text)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", text, flags=re.DOTALL)
        if not match:
            raise ValueError("No JSON object found in LLM response.")
        value = json.loads(match.group(0))

    if not isinstance(value, dict):
        raise ValueError("LLM response must be a JSON object.")
    return value


def get_source_lines(state: AgentState) -> list[str]:
    existing = state.get("source_lines")
    if existing:
        return existing
    if state.get("request_type") == "text":
        return split_source_lines(state.get("source_text", ""))
    return split_source_lines(state.get("extracted_text", ""))


def build_numbered_receipt_body(state: AgentState) -> str:
    source_lines = get_source_lines(state)
    parts = [format_numbered_source_text(source_lines)]
    comment = state.get("comment", "").strip()
    if comment:
        parts.append(f"User comment:\n{comment}")
    return "\n\n".join(parts)


def build_analysis_text(state: AgentState) -> str:
    if state.get("request_type") == "text":
        return state.get("source_text", "").strip()

    parts = [
        state.get("extracted_text", "").strip(),
        state.get("comment", "").strip(),
    ]
    return "\n\n".join(part for part in parts if part)


def build_analysis_user_message(analysis_text: str, validation_error: str, raw_response: str) -> str:
    if not validation_error:
        return analysis_text

    return (
        "The previous response did not match the required JSON schema.\n"
        f"Validation error: {validation_error}\n"
        f"Previous response: {raw_response}\n"
        "Return only valid JSON for the same input text:\n"
        f"{analysis_text}"
    )


def build_structure_user_message(state: AgentState, validation_error: str, raw_response: str) -> str:
    feedback = feedback_text_for_target(state, "structure_correction")
    parts = []
    if feedback:
        parts.append(
            "User says the previous structure or extraction was wrong. "
            "Use this feedback to produce a corrected receipt structure.\n"
            f"Feedback: {feedback}"
        )
        if state.get("receipt_structure"):
            parts.append(f"Previous structure JSON:\n{json.dumps(state['receipt_structure'], ensure_ascii=False)}")
        if state.get("purchase_items"):
            parts.append(
                "Previous extracted data with sources:\n"
                f"{format_receipt_with_sources(state)}"
            )
        source_lines = get_source_lines(state)
        if source_lines:
            parts.append(
                "Numbered receipt text:\n"
                f"{format_numbered_source_text(source_lines)}"
            )
    if validation_error:
        parts.append(
            "The previous response did not match the required JSON schema.\n"
            f"Validation error: {validation_error}\n"
            f"Previous response: {raw_response}"
        )
    parts.append(f"Receipt text:\n{build_numbered_receipt_body(state)}")
    return "\n\n".join(parts)


def build_receipt_parts_user_message(state: AgentState, validation_error: str, raw_response: str) -> str:
    receipt_body = build_numbered_receipt_body(state)
    structure = state.get("receipt_structure")
    if not validation_error:
        if not structure:
            return receipt_body
        return (
            "Receipt structure/rules JSON:\n"
            f"{json.dumps(structure, ensure_ascii=False)}\n\n"
            "Receipt text (line numbers for source_lines references):\n"
            f"{receipt_body}"
        )

    return (
        "The previous response did not match the required JSON schema.\n"
        f"Validation error: {validation_error}\n"
        f"Previous response: {raw_response}\n"
        "Return only valid JSON for the same receipt text:\n"
        f"{build_receipt_parts_user_message(state, '', '')}"
    )


def structure_from_pattern_payload(payload: dict[str, Any]) -> ReceiptStructure:
    structure = payload.get("receipt_structure")
    if isinstance(structure, dict):
        return ReceiptStructure.model_validate(structure)

    return ReceiptStructure(
        merchant_name=payload.get("merchant_name"),
        structure_description=str(payload.get("structure_description") or "Reusable receipt structure."),
        extraction_prompt=str(payload.get("extraction_prompt") or "Extract receipt purchase items using this reusable structure."),
        validation_rules=list(payload.get("validation_rules") or []),
        ignore_rules=list(payload.get("ignore_rules") or []),
        multi_line_item_rules=list(payload.get("multi_line_item_rules") or []),
        confidence=float(payload.get("confidence") or 0.8),
    )


def build_receipt_pattern_confirmation_question(state: AgentState) -> str:
    structure = state.get("receipt_structure") or {}
    extracted = receipt_parts_from_state(state)
    sum_validation = state.get("receipt_sum_validation") or {}
    source_lines = get_source_lines(state)
    numbered_source = format_numbered_source_text(source_lines) if source_lines else "(пусто)"
    extracted_with_sources = format_receipt_with_sources(state)
    unresolved_feedback = format_unresolved_feedback(state)
    return (
        "Проверьте разбор структуры чека и извлеченные данные.\n\n"
        "Структура:\n"
        f"{json.dumps(structure, ensure_ascii=False, indent=2)}\n\n"
        "Исходный текст (OCR):\n"
        f"{numbered_source}\n\n"
        "Извлеченные данные с источниками:\n"
        f"{extracted_with_sources}\n\n"
        "Нормализация названий:\n"
        f"{format_name_normalizations(state)}\n\n"
        "Категории трат:\n"
        f"{format_expense_categories(state)}\n\n"
        "Извлеченные данные (JSON):\n"
        f"{json.dumps(extracted, ensure_ascii=False, indent=2)}\n\n"
        "Purchase datetime:\n"
        f"{state.get('purchase_datetime') or '(missing)'} "
        f"(source={state.get('purchase_datetime_source') or 'unknown'})\n\n"
        "Проверка суммы:\n"
        f"{json.dumps(sum_validation, ensure_ascii=False, indent=2)}\n\n"
        "Если неверна цитата источника — вероятна ошибка OCR. "
        "Если цитата верна, а поле неверно — ошибка разбора LLM. "
        "Если исходное название верно, а нормализация неверна — ошибка нормализации.\n"
        "Если категория неверна — укажите в ответе номер товара и правильную категорию.\n"
        "Если все верно, ответьте 'да'. Если есть ошибка, опишите что исправить."
    )


def is_positive_hitl_answer(answer: str) -> bool:
    normalized = answer.strip().lower()
    return normalized in {"да", "yes", "y", "ok", "okay", "верно", "правильно", "true", "+"}


def receipt_parts_from_state(state: AgentState) -> dict:
    return strip_source_metadata(
        {
            "store_name": state.get("store_name"),
            "purchase_datetime": state.get("purchase_datetime"),
            "purchase_items": [
                _strip_name_normalization_metadata(_strip_expense_category_metadata(item))
                for item in state.get("purchase_items", [])
            ],
            "receipt_total": state.get("receipt_total"),
            "store_details": state.get("store_details"),
            "additional_details": state.get("additional_details"),
        }
    )


def _strip_expense_category_metadata(item: dict[str, Any]) -> dict[str, Any]:
    keys = {
        "expense_category_confidence",
        "expense_category_reason",
        "expense_category_low_confidence",
    }
    return {key: value for key, value in item.items() if key not in keys}


def _strip_name_normalization_metadata(item: dict[str, Any]) -> dict[str, Any]:
    keys = {
        "raw_name",
        "name_normalization_source",
        "name_normalization_confidence",
        "name_alias_id",
        "name_issue_types",
        "name_normalization_low_confidence",
    }
    return {key: value for key, value in item.items() if key not in keys}


def prepare_items_for_normalization(purchase_items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    prepared: list[dict[str, Any]] = []
    for item in purchase_items:
        updated = dict(item)
        raw_name = str(updated.get("raw_name") or updated.get("name") or "").strip()
        updated["raw_name"] = raw_name
        if not updated.get("name"):
            updated["name"] = raw_name
        prepared.append(updated)
    return prepared


def format_name_normalizations(state: AgentState) -> str:
    lines: list[str] = []
    for item in state.get("purchase_items") or []:
        raw_name = str(item.get("raw_name") or item.get("name") or "?")
        name = str(item.get("name") or raw_name)
        source = item.get("name_normalization_source") or "passthrough"
        confidence = item.get("name_normalization_confidence")
        confidence_text = f", {confidence:.2f}" if isinstance(confidence, (int, float)) else ""

        if raw_name == name:
            if source == "passthrough":
                lines.append(f"• {name} (без изменений)")
            else:
                lines.append(f"• {name} ({source}{confidence_text}, без изменений)")
            continue

        suffix = " [низкая уверенность]" if item.get("name_normalization_low_confidence") else ""
        lines.append(f"• {raw_name} -> {name} ({source}{confidence_text}){suffix}")

    return "\n".join(lines) if lines else "(нет позиций)"


def format_expense_categories(state: AgentState) -> str:
    lines: list[str] = []
    for item in state.get("purchase_items") or []:
        name = str(item.get("name") or item.get("raw_name") or "?")
        category_id = item.get("expense_category_id")
        category_name = item.get("expense_category_name")
        if not category_id or not category_name:
            lines.append(f"• {name} (без категории)")
            continue

        confidence = item.get("expense_category_confidence")
        confidence_text = f", {confidence:.2f}" if isinstance(confidence, (int, float)) else ""
        suffix = " [низкая уверенность]" if item.get("expense_category_low_confidence") else ""
        lines.append(f"• {name} -> {category_name} ({category_id}{confidence_text}){suffix}")

    return "\n".join(lines) if lines else "(нет позиций)"


def feedback_targets_categories_only(feedback: str) -> bool:
    normalized = feedback.strip().lower()
    if not normalized:
        return False

    category_keywords = (
        "категор",
        "продукт",
        "транспорт",
        "хозтовар",
        "гигиен",
        "одежд",
        "коммунал",
        "кафе",
        "ресторан",
        "досуг",
        "образован",
        "дети",
        "финанс",
        "подарк",
        "непредвид",
        "прочее",
        "category",
    )
    structure_keywords = ("структур", "ocr", "сумм", "цен", "итог", "извлеч", "чек", "магазин", "source", "источник")
    name_keywords = ("назван", "нормализ", "бренд", "name ")

    if not any(keyword in normalized for keyword in category_keywords):
        return False
    if any(keyword in normalized for keyword in structure_keywords):
        return False
    if any(keyword in normalized for keyword in name_keywords):
        return False
    return True


def feedback_targets_names_only(feedback: str) -> bool:
    normalized = feedback.strip().lower()
    if not normalized:
        return False

    name_keywords = ("назван", "нормализ", "товар ", "товара ", "name ", "item ", "бренд")
    structure_keywords = ("структур", "ocr", "сумм", "цен", "итог", "извлеч", "чек", "магазин", "source", "источник")
    if not any(keyword in normalized for keyword in name_keywords):
        return False
    return not any(keyword in normalized for keyword in structure_keywords)


def pattern_payload_from_state(state: AgentState) -> dict[str, Any]:
    structure = state.get("receipt_structure") or {}
    return {
        "pattern_id": state.get("receipt_pattern_id"),
        "merchant_name": structure.get("merchant_name") or state.get("store_name"),
        "merchant_inn": extract_merchant_inn(state.get("analysis_text", "")),
        "structure_description": structure.get("structure_description"),
        "extraction_prompt": structure.get("extraction_prompt"),
        "validation_rules": structure.get("validation_rules") or [],
        "ignore_rules": structure.get("ignore_rules") or [],
        "multi_line_item_rules": structure.get("multi_line_item_rules") or [],
        "confidence": structure.get("confidence"),
        "receipt_structure": structure,
        "last_confirmed_extraction": receipt_parts_from_state(state),
        "success_count": 1,
        "failure_count": 0,
    }


def build_final_receipt_answer(state: AgentState, *, pattern_saved: bool, aliases_saved: bool = False) -> str:
    purchase_items = state.get("purchase_items") or []
    sum_validation = state.get("receipt_sum_validation") or {}
    purchase_datetime = state.get("purchase_datetime") or "не найдено"
    saved_text = "Паттерн сохранен для повторного использования." if pattern_saved else "Паттерн не сохранен: Qdrant/Ollama недоступны или вернули ошибку."
    aliases_text = " Алиасы названий сохранены." if aliases_saved else ""
    return (
        "Чек разобран и подтвержден. "
        f"Магазин: {state.get('store_name') or 'не найден'}. "
        f"Покупок: {len(purchase_items)}. "
        f"Итог: {state.get('receipt_total') or 'не найден'}. "
        f"Проверка суммы: {'ok' if sum_validation.get('matches') else 'failed'}. "
        f"{saved_text}{aliases_text}"
    )


def analysis_result_to_state(
    analysis: InitialPurchaseAnalysis,
    *,
    attempts: int,
    analysis_text: str,
) -> dict:
    if analysis.probability < PURCHASE_CONFIDENCE_THRESHOLD:
        final_answer = (
            "Не похоже, что в сообщении есть достаточно информации о покупках. "
            f"Вероятность: {analysis.probability:.2f}. Комментарий: {analysis.comment}"
        )
    else:
        final_answer = (
            "Первичный анализ пройден. "
            f"Вероятность информации о покупках: {analysis.probability:.2f}. "
            f"Комментарий: {analysis.comment}"
        )

    return {
        "analysis_text": analysis_text,
        "purchase_probability": analysis.probability,
        "analysis_comment": analysis.comment,
        "analysis_attempts": attempts,
        "final_answer": final_answer,
        "history": [f"[initial_analysis] probability={analysis.probability:.2f}, attempts={attempts}"],
    }


def receipt_parts_result_to_state(
    receipt_parts: ReceiptParts,
    *,
    attempts: int,
    source_lines: list[str] | None = None,
    fallback_purchase_datetime: str | None = None,
) -> dict:
    purchase_items = [item.model_dump() for item in receipt_parts.purchase_items]
    sum_validation = validate_receipt_total(purchase_items, receipt_parts.receipt_total)
    purchase_datetime = receipt_parts.purchase_datetime or fallback_purchase_datetime
    purchase_datetime_source = "receipt_extracted" if receipt_parts.purchase_datetime else "system_now"
    final_answer = (
        f"Purchase datetime: {purchase_datetime or '(missing)'}. "
        "Чек разобран на части. "
        f"Магазин: {receipt_parts.store_name or 'не найден'}. "
        f"Покупок: {len(purchase_items)}. "
        f"Итог: {receipt_parts.receipt_total or 'не найден'}. "
        f"Проверка суммы: {'ok' if sum_validation['matches'] else 'failed'}."
    )

    result: dict[str, Any] = {
        "store_name": receipt_parts.store_name,
        "purchase_datetime": purchase_datetime,
        "purchase_datetime_source": purchase_datetime_source,
        "purchase_items": purchase_items,
        "receipt_total": receipt_parts.receipt_total,
        "store_details": receipt_parts.store_details,
        "additional_details": receipt_parts.additional_details,
        "receipt_parts_attempts": attempts,
        "receipt_sum_validation": sum_validation,
        "final_answer": final_answer,
        "history": [f"[extract_receipt_parts] items={len(purchase_items)}, attempts={attempts}, sum_matches={sum_validation['matches']}"],
    }

    if source_lines:
        result.update(
            enrich_receipt_extraction(
                store_name=receipt_parts.store_name,
                store_name_source_lines=receipt_parts.store_name_source_lines,
                store_name_source_text=receipt_parts.store_name_source_text,
                purchase_datetime=purchase_datetime,
                purchase_datetime_source_lines=receipt_parts.purchase_datetime_source_lines,
                purchase_datetime_source_text=receipt_parts.purchase_datetime_source_text,
                purchase_items=purchase_items,
                receipt_total=receipt_parts.receipt_total,
                receipt_total_source_lines=receipt_parts.receipt_total_source_lines,
                receipt_total_source_text=receipt_parts.receipt_total_source_text,
                ocr_lines=source_lines,
            )
        )

    return result


def parse_hitl_feedback_response(text: str) -> HitlFeedbackParseResult:
    stripped = text.strip()
    try:
        value = json.loads(stripped)
    except json.JSONDecodeError:
        object_match = re.search(r"\{.*\}", stripped, flags=re.DOTALL)
        if object_match:
            value = json.loads(object_match.group(0))
        else:
            array_match = re.search(r"\[.*\]", stripped, flags=re.DOTALL)
            if not array_match:
                raise ValueError("No JSON object or array found in LLM response.") from None
            value = json.loads(array_match.group(0))

    if isinstance(value, list):
        payload = {"tasks": value}
    elif isinstance(value, dict):
        if isinstance(value.get("tasks"), list):
            payload = value
        elif "task_type" in value and "raw_fragment" in value:
            payload = {"tasks": [value]}
        else:
            raise ValueError("LLM response object must contain a 'tasks' array.")
    else:
        raise ValueError("LLM response must be a JSON object or array.")

    return HitlFeedbackParseResult.model_validate(payload)


def get_hitl_feedback_tasks(
    state: AgentState,
    task_type: HitlFeedbackTaskType | None = None,
) -> list[dict[str, Any]]:
    tasks = [dict(task) for task in state.get("hitl_feedback_tasks") or []]
    if task_type is None:
        return tasks
    return [task for task in tasks if task.get("task_type") == task_type]


def feedback_text_for_target(state: AgentState, task_type: HitlFeedbackTaskType) -> str:
    tasks = get_hitl_feedback_tasks(state, task_type)
    if tasks:
        return "\n".join(str(task.get("raw_fragment") or "").strip() for task in tasks if task.get("raw_fragment"))
    return state.get("receipt_pattern_feedback", "").strip()


def build_hitl_feedback_queue(tasks: list[dict[str, Any]]) -> list[str]:
    queue: list[str] = []
    by_type = {task.get("task_type") for task in tasks if not task.get("ambiguous")}
    if "structure_correction" in by_type:
        queue.append("describe_receipt_structure")
    if "item_name_correction" in by_type:
        queue.append("normalize_product_names")
    if "item_category_correction" in by_type:
        queue.append("categorize_purchase_items")
    return queue


def build_hitl_feedback_context(tasks: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "structure_tasks": [task for task in tasks if task.get("task_type") == "structure_correction"],
        "name_tasks": [task for task in tasks if task.get("task_type") == "item_name_correction"],
        "category_tasks": [task for task in tasks if task.get("task_type") == "item_category_correction"],
    }


def resolve_hitl_item_tasks(
    tasks: list[dict[str, Any]],
    purchase_items: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    resolved: list[dict[str, Any]] = []
    unresolved: list[dict[str, Any]] = []
    items_count = len(purchase_items)

    for task in tasks:
        task_copy = dict(task)
        item_index = task_copy.get("item_index")
        if task_copy.get("ambiguous"):
            task_copy["resolution_error"] = "ambiguous_task"
            unresolved.append(task_copy)
            continue
        if item_index is None:
            task_copy["resolution_error"] = "missing_item_index"
            unresolved.append(task_copy)
            continue
        if not isinstance(item_index, int) or item_index < 0 or item_index >= items_count:
            task_copy["resolution_error"] = "item_index_out_of_range"
            unresolved.append(task_copy)
            continue
        resolved.append(task_copy)

    return resolved, unresolved


def merge_hitl_unresolved(state: AgentState, new_items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    merged = [dict(item) for item in state.get("hitl_feedback_unresolved") or []]
    for item in new_items:
        if item not in merged:
            merged.append(item)
    return merged


def feedback_replay_active(state: AgentState) -> bool:
    return bool(state.get("hitl_feedback_raw"))


def format_unresolved_feedback(state: AgentState) -> str:
    unresolved = state.get("hitl_feedback_unresolved") or []
    if not unresolved:
        return ""
    lines = ["", "Неразрешенные правки:"]
    lines.extend(
        f"- {item.get('raw_fragment') or item.get('desired_value') or 'нужно уточнение'}"
        for item in unresolved
    )
    lines.append("")
    return "\n".join(lines)
