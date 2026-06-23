import json
import re
from copy import deepcopy
from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.runnables import RunnableConfig
from pydantic import ValidationError

from config.settings import settings
from src.core.debug import debug_event
from src.core.llm import get_llm_registry
from src.core.product_name_aliases import ProductNameAliasStore
from src.core.prompts import get_prompt_spec

from ..state import AgentState
from .helpers import (
    feedback_replay_active,
    get_hitl_feedback_tasks,
    merge_hitl_unresolved,
    prepare_items_for_normalization,
    resolve_hitl_item_tasks,
)
from .llm import ainvoke_plain_with_server_log, empty_llm_response_error, message_content_to_text
from .models import ProductNameNormalization, ProductNamesNormalizationResult


def build_normalize_user_message(
    state: AgentState,
    pending_items: list[dict[str, Any]],
    feedback_tasks: list[dict[str, Any]],
    validation_error: str,
    raw_response: str,
) -> str:
    parts: list[str] = []
    if feedback_tasks:
        feedback = "\n".join(str(task.get("raw_fragment") or "").strip() for task in feedback_tasks if task.get("raw_fragment"))
        parts.append(
            "User feedback says the previous normalization or item names were wrong. "
            "Use this feedback to correct product names.\n"
            f"Feedback: {feedback}"
        )
    if validation_error:
        parts.append(
            "The previous response did not match the required JSON schema.\n"
            f"Validation error: {validation_error}\n" 
            f"Previous response: {raw_response}"
        )

    payload = {
        "store_name": state.get("store_name"),
        "items": pending_items,
    }
    parts.append("Items to normalize as JSON:\n" + json.dumps(payload, ensure_ascii=False))
    return "\n\n".join(parts)


def apply_qdrant_match(item: dict[str, Any], match) -> dict[str, Any]:
    updated = dict(item)
    normalized_name = str(match.payload.get("normalized_name") or item.get("raw_name") or item.get("name") or "")
    updated["name"] = normalized_name
    updated["name_normalization_source"] = "qdrant"
    updated["name_normalization_confidence"] = float(match.score)
    updated["name_alias_id"] = match.alias_id
    updated["name_issue_types"] = list(match.payload.get("issue_types") or [])
    updated["name_normalization_low_confidence"] = False
    return updated


def apply_passthrough(item: dict[str, Any]) -> dict[str, Any]:
    updated = dict(item)
    raw_name = str(updated.get("raw_name") or updated.get("name") or "")
    updated["raw_name"] = raw_name
    updated["name"] = raw_name
    updated["name_normalization_source"] = "passthrough"
    updated["name_normalization_confidence"] = 1.0
    updated["name_alias_id"] = None
    updated["name_issue_types"] = []
    updated["name_normalization_low_confidence"] = False
    return updated


def apply_llm_normalization(item: dict[str, Any], normalization) -> dict[str, Any]:
    updated = dict(item)
    raw_name = str(updated.get("raw_name") or updated.get("name") or "").strip()
    normalized_name = str(normalization.normalized_name or "").strip() or raw_name
    updated["name"] = normalized_name
    updated["name_normalization_source"] = "llm"
    updated["name_normalization_confidence"] = normalization.confidence
    updated["name_alias_id"] = None
    updated["name_issue_types"] = list(normalization.issue_types)
    updated["name_normalization_low_confidence"] = (
        normalization.confidence < settings.product_name_llm_low_confidence_threshold
    )
    return updated


def map_llm_normalizations(
    pending_for_llm: list[dict[str, Any]],
    llm_items: list[ProductNameNormalization],
) -> dict[int, ProductNameNormalization]:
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

    mapped: dict[int, ProductNameNormalization] = {}
    for pending in pending_for_llm:
        if pending["index"] in by_index:
            mapped[pending["index"]] = by_index[pending["index"]]
        elif pending["index"] in by_one_based_index:
            mapped[pending["index"]] = by_one_based_index[pending["index"]]
    return mapped


def parse_product_names_normalization_response(text: str) -> ProductNamesNormalizationResult:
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
        elif "normalized_name" in value and "index" in value:
            payload = {"items": [value]}
        else:
            raise ValueError("LLM response object must contain an 'items' array.")
    else:
        raise ValueError("LLM response must be a JSON object or array.")

    return ProductNamesNormalizationResult.model_validate(payload)


async def node_normalize_product_names(state: AgentState, config: RunnableConfig) -> dict:
    debug_event("node_enter", node="normalize_product_names")
    purchase_items = deepcopy(state.get("purchase_items") or [])
    if not purchase_items:
        return {
            "name_normalization_attempts": 0,
            "history": ["[normalize_product_names] skipped: no purchase_items"],
        }

    if not settings.product_name_normalization_enabled:
        normalized_items = [apply_passthrough(item) for item in prepare_items_for_normalization(purchase_items)]
        return {
            "purchase_items": normalized_items,
            "name_normalization_attempts": 0,
            "history": ["[normalize_product_names] skipped by settings"],
        }

    prepared_items = prepare_items_for_normalization(purchase_items)
    alias_store = ProductNameAliasStore()
    final_items: list[dict[str, Any] | None] = [None] * len(prepared_items)
    pending_for_llm: list[dict[str, Any]] = []
    feedback_tasks = get_hitl_feedback_tasks(state, "item_name_correction")
    resolved_feedback_tasks, unresolved_feedback_tasks = resolve_hitl_item_tasks(feedback_tasks, purchase_items)
    targeted_indexes = {int(task["item_index"]) for task in resolved_feedback_tasks if task.get("item_index") is not None}
    targeted_mode = bool(feedback_tasks)

    for index, item in enumerate(prepared_items):
        if targeted_mode and index not in targeted_indexes:
            final_items[index] = dict(item)
            continue

        raw_name = str(item.get("raw_name") or item.get("name") or "").strip()
        if not raw_name:
            final_items[index] = apply_passthrough(item)
            continue

        match = await alias_store.find(raw_name)
        if match is not None:
            debug_event(
                "product_name_alias_hit",
                node="normalize_product_names",
                raw_name=raw_name,
                match_type=match.match_type,
                score=match.score,
                alias_id=match.alias_id,
            )
            final_items[index] = apply_qdrant_match(item, match)
            continue

        pending_for_llm.append(
            {
                "index": index,
                "raw_name": raw_name,
                "source_text": item.get("source_text"),
            }
        )

    attempts = 0
    if pending_for_llm:
        llm_registry = get_llm_registry(config)
        prompt_spec = get_prompt_spec("normalize_product_names")
        llm = llm_registry.get(prompt_spec.profile) if prompt_spec.profile else llm_registry.by_power("fast")
        validation_error = ""
        raw_response = ""
        llm_result: ProductNamesNormalizationResult | None = None

        for attempt in range(1, 3):
            attempts = attempt
            messages = [
                SystemMessage(content=prompt_spec.prompt),
                HumanMessage(
                    content=build_normalize_user_message(
                        state,
                        pending_for_llm,
                        resolved_feedback_tasks,
                        validation_error,
                        raw_response,
                    )
                ),
            ]
            llm_kwargs = prompt_spec.invocation_kwargs()
            debug_event(
                "llm_call",
                node="normalize_product_names",
                profile=llm.profile,
                model=llm.model_name,
                attempt=attempt,
                pending_count=len(pending_for_llm),
                llm_kwargs=llm_kwargs,
            )
            response = await ainvoke_plain_with_server_log(
                llm,
                "normalize_product_names",
                messages,
                attempt=attempt,
                **llm_kwargs,
            )
            raw_response = message_content_to_text(response.content).strip()
            debug_event("llm_response", node="normalize_product_names", attempt=attempt, response=raw_response)
            try:
                if not raw_response:
                    raise ValueError(empty_llm_response_error(response))
                llm_result = parse_product_names_normalization_response(raw_response)
                debug_event(
                    "validation_ok",
                    node="normalize_product_names",
                    attempt=attempt,
                    parsed_count=len(llm_result.items),
                )
                break
            except (ValueError, ValidationError) as exc:
                validation_error = str(exc)
                debug_event("validation_error", node="normalize_product_names", attempt=attempt, error=validation_error)

        llm_by_index = map_llm_normalizations(pending_for_llm, llm_result.items) if llm_result else {}
        for pending in pending_for_llm:
            index = pending["index"]
            normalization = llm_by_index.get(index)
            if normalization is None:
                final_items[index] = apply_passthrough(prepared_items[index])
            else:
                final_items[index] = apply_llm_normalization(prepared_items[index], normalization)

    for index, item in enumerate(final_items):
        if item is None:
            final_items[index] = apply_passthrough(prepared_items[index])

    changed_count = sum(
        1
        for item in final_items
        if item and str(item.get("raw_name") or "") != str(item.get("name") or "")
    )
    return {
        "purchase_items": final_items,
        "name_normalization_attempts": attempts,
        "hitl_feedback_unresolved": merge_hitl_unresolved(state, unresolved_feedback_tasks),
        "history": [
            f"[normalize_product_names] items={len(final_items)}, changed={changed_count}, llm_pending={len(pending_for_llm)}, attempts={attempts}"
        ],
    }


def route_after_normalize_product_names(state: AgentState) -> str:
    if feedback_replay_active(state):
        debug_event("route", node="normalize_product_names", selected="feedback_replay_router")
        return "feedback_replay_router"
    debug_event("route", node="normalize_product_names", selected="categorize_purchase_items")
    return "categorize_purchase_items"
