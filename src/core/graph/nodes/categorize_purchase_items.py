import json
import re
from copy import deepcopy
from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.runnables import RunnableConfig
from pydantic import ValidationError

from config.settings import settings
from src.core.debug import debug_event
from src.core.expense_categories import (
    FALLBACK_CATEGORY_ID,
    ExpenseCategory,
    categories_for_prompt,
    category_by_id,
    load_expense_categories,
)
from src.core.llm import get_llm_registry
from src.core.prompts import get_prompt_spec

from ..state import AgentState
from .helpers import feedback_replay_active, get_hitl_feedback_tasks, merge_hitl_unresolved, resolve_hitl_item_tasks
from .llm import ainvoke_plain_with_server_log, empty_llm_response_error, message_content_to_text
from .models import PurchaseItemCategory, PurchaseItemsCategorizationResult


def build_categorize_user_message(
    state: AgentState,
    pending_items: list[dict[str, Any]],
    categories: list[dict[str, Any]],
    feedback_tasks: list[dict[str, Any]],
    validation_error: str,
    raw_response: str,
) -> str:
    parts: list[str] = []
    if feedback_tasks:
        feedback = "\n".join(str(task.get("raw_fragment") or "").strip() for task in feedback_tasks if task.get("raw_fragment"))
        parts.append(
            "User feedback says the previous expense categories were wrong. "
            "Use this feedback to correct categories.\n"
            f"Feedback: {feedback}"
        )
    if validation_error:
        parts.append(
            "The previous response did not match the required JSON schema or contained unknown category_id values.\n"
            f"Validation error: {validation_error}\n"
            f"Previous response: {raw_response}"
        )

    payload = {
        "store_name": state.get("store_name"),
        "categories": categories,
        "items": pending_items,
    }
    parts.append("Items to categorize as JSON:\n" + json.dumps(payload, ensure_ascii=False))
    return "\n\n".join(parts)


def map_llm_categories(
    pending_for_llm: list[dict[str, Any]],
    llm_items: list[PurchaseItemCategory],
) -> dict[int, PurchaseItemCategory]:
    if not pending_for_llm or not llm_items:
        return {}

    by_index = {item.index: item for item in llm_items}
    if all(pending["index"] in by_index for pending in pending_for_llm):
        return by_index

    by_one_based_index = {item.index - 1: item for item in llm_items}
    if all(pending["index"] in by_one_based_index for pending in pending_for_llm):
        return by_one_based_index

    if len(llm_items) == len(pending_for_llm):
        return {pending["index"]: llm_items[position] for position, pending in enumerate(pending_for_llm)}

    mapped: dict[int, PurchaseItemCategory] = {}
    for pending in pending_for_llm:
        if pending["index"] in by_index:
            mapped[pending["index"]] = by_index[pending["index"]]
        elif pending["index"] in by_one_based_index:
            mapped[pending["index"]] = by_one_based_index[pending["index"]]
    return mapped


def parse_purchase_items_categorization_response(text: str) -> PurchaseItemsCategorizationResult:
    """Accept both {"items": [...]} and a bare JSON array from the LLM."""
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
        payload = {"items": value}
    elif isinstance(value, dict):
        if isinstance(value.get("items"), list):
            payload = value
        elif "category_id" in value and "index" in value:
            payload = {"items": [value]}
        else:
            raise ValueError("LLM response object must contain an 'items' array.")
    else:
        raise ValueError("LLM response must be a JSON object or array.")

    return PurchaseItemsCategorizationResult.model_validate(payload)


def validate_category_ids(
    result: PurchaseItemsCategorizationResult,
    known_ids: set[str],
) -> list[str]:
    invalid: list[str] = []
    for item in result.items:
        if item.category_id not in known_ids:
            invalid.append(item.category_id)
    return invalid


def apply_category(
    item: dict[str, Any],
    category: PurchaseItemCategory,
    categories: dict[str, ExpenseCategory],
    *,
    force_fallback: bool = False,
) -> dict[str, Any]:
    updated = dict(item)
    category_id = FALLBACK_CATEGORY_ID if force_fallback else category.category_id
    if category_id not in categories:
        category_id = FALLBACK_CATEGORY_ID
    expense_category = categories[category_id]
    confidence = category.confidence if not force_fallback else min(category.confidence, 0.4)
    updated["expense_category_id"] = category_id
    updated["expense_category_name"] = expense_category.name
    updated["expense_category_confidence"] = confidence
    updated["expense_category_reason"] = category.reason
    updated["expense_category_low_confidence"] = (
        confidence < settings.expense_category_llm_low_confidence_threshold
    )
    return updated


def prepare_items_for_categorization(purchase_items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    prepared: list[dict[str, Any]] = []
    for index, item in enumerate(purchase_items):
        name = str(item.get("name") or item.get("raw_name") or "").strip()
        prepared.append(
            {
                "index": index,
                "name": name,
                "raw_name": item.get("raw_name"),
                "price": item.get("price"),
            }
        )
    return prepared


async def node_categorize_purchase_items(state: AgentState, config: RunnableConfig) -> dict:
    debug_event("node_enter", node="categorize_purchase_items")
    purchase_items = deepcopy(state.get("purchase_items") or [])
    if not purchase_items:
        return {
            "expense_categorization_attempts": 0,
            "history": ["[categorize_purchase_items] skipped: no purchase_items"],
        }

    if not settings.expense_categorization_enabled:
        return {
            "purchase_items": purchase_items,
            "expense_categorization_attempts": 0,
            "history": ["[categorize_purchase_items] skipped by settings"],
        }

    categories_tuple = load_expense_categories()
    categories_lookup = category_by_id(categories_tuple)
    known_ids = set(categories_lookup)
    prompt_categories = categories_for_prompt(categories_tuple)
    prepared_items = prepare_items_for_categorization(purchase_items)
    feedback_tasks = get_hitl_feedback_tasks(state, "item_category_correction")
    resolved_feedback_tasks, unresolved_feedback_tasks = resolve_hitl_item_tasks(feedback_tasks, purchase_items)
    targeted_indexes = {int(task["item_index"]) for task in resolved_feedback_tasks if task.get("item_index") is not None}
    targeted_mode = bool(feedback_tasks)
    llm_items = [item for item in prepared_items if not targeted_mode or item["index"] in targeted_indexes]

    if targeted_mode and not llm_items:
        return {
            "purchase_items": purchase_items,
            "expense_categorization_attempts": 0,
            "hitl_feedback_unresolved": merge_hitl_unresolved(state, unresolved_feedback_tasks),
            "history": ["[categorize_purchase_items] skipped: no resolvable feedback targets"],
        }

    llm_registry = get_llm_registry(config)
    prompt_spec = get_prompt_spec("categorize_purchase_items")
    llm = llm_registry.get(prompt_spec.profile) if prompt_spec.profile else llm_registry.by_power("fast")
    validation_error = ""
    raw_response = ""
    llm_result: PurchaseItemsCategorizationResult | None = None
    attempts = 0

    for attempt in range(1, 3):
        attempts = attempt
        messages = [
            SystemMessage(content=prompt_spec.prompt),
            HumanMessage(
                content=build_categorize_user_message(
                    state,
                    llm_items,
                    prompt_categories,
                    resolved_feedback_tasks,
                    validation_error,
                    raw_response,
                )
            ),
        ]
        llm_kwargs = prompt_spec.invocation_kwargs()
        debug_event(
            "llm_call",
            node="categorize_purchase_items",
            profile=llm.profile,
            model=llm.model_name,
            attempt=attempt,
            item_count=len(llm_items),
            llm_kwargs=llm_kwargs,
        )
        response = await ainvoke_plain_with_server_log(
            llm,
            "categorize_purchase_items",
            messages,
            attempt=attempt,
            **llm_kwargs,
        )
        raw_response = message_content_to_text(response.content).strip()
        debug_event("llm_response", node="categorize_purchase_items", attempt=attempt, response=raw_response)
        try:
            if not raw_response:
                raise ValueError(empty_llm_response_error(response))
            llm_result = parse_purchase_items_categorization_response(raw_response)
            invalid_ids = validate_category_ids(llm_result, known_ids)
            if invalid_ids:
                raise ValueError(f"Unknown category_id values: {', '.join(sorted(set(invalid_ids)))}")
            debug_event(
                "validation_ok",
                node="categorize_purchase_items",
                attempt=attempt,
                parsed_count=len(llm_result.items),
            )
            break
        except (ValueError, ValidationError) as exc:
            validation_error = str(exc)
            debug_event("validation_error", node="categorize_purchase_items", attempt=attempt, error=validation_error)

    llm_by_index = map_llm_categories(llm_items, llm_result.items) if llm_result else {}
    final_items: list[dict[str, Any]] = []
    for pending in prepared_items:
        index = pending["index"]
        if targeted_mode and index not in targeted_indexes:
            final_items.append(dict(purchase_items[index]))
            continue
        categorization = llm_by_index.get(index)
        if categorization is None:
            fallback = PurchaseItemCategory(
                index=index,
                category_id=FALLBACK_CATEGORY_ID,
                confidence=0.0,
                reason="missing from LLM response",
            )
            final_items.append(apply_category(purchase_items[index], fallback, categories_lookup, force_fallback=True))
            continue

        force_fallback = bool(validation_error) and categorization.category_id not in known_ids
        final_items.append(
            apply_category(
                purchase_items[index],
                categorization,
                categories_lookup,
                force_fallback=force_fallback,
            )
        )

    categorized_count = sum(1 for item in final_items if item.get("expense_category_id"))
    return {
        "purchase_items": final_items,
        "expense_categorization_attempts": attempts,
        "hitl_feedback_unresolved": merge_hitl_unresolved(state, unresolved_feedback_tasks),
        "history": [
            f"[categorize_purchase_items] items={len(final_items)}, categorized={categorized_count}, attempts={attempts}"
        ],
    }


def route_after_categorize_purchase_items(state: AgentState) -> str:
    if feedback_replay_active(state):
        debug_event("route", node="categorize_purchase_items", selected="feedback_replay_router")
        return "feedback_replay_router"
    debug_event("route", node="categorize_purchase_items", selected="confirm_receipt_pattern")
    return "confirm_receipt_pattern"
