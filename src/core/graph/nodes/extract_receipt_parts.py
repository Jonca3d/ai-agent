import json

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.runnables import RunnableConfig
from pydantic import ValidationError

from src.core.debug import debug_event
from src.core.llm import get_llm_registry
from src.core.llm.tools import validate_receipt_total_tool
from src.core.prompts import get_prompt_spec

from ..state import AgentState
from .helpers import (
    build_receipt_parts_user_message,
    feedback_replay_active,
    extract_json_object,
    get_source_lines,
    preview_text,
    receipt_parts_result_to_state,
)
from .llm import ainvoke_plain_with_server_log, empty_llm_response_error, message_content_to_text
from .models import ReceiptItem, ReceiptParts


async def _apply_validation_tool(result: dict, config: RunnableConfig) -> dict:
    """Run the deterministic receipt-sum validation through the real tool.

    This makes ``validate_receipt_total_tool`` a genuinely invoked agent tool
    (and an observable span in LangFuse) instead of a plain function call.
    """
    debug_event("tool_call", node="extract_receipt_parts", tool="validate_receipt_total_tool")
    tool_output = await validate_receipt_total_tool.ainvoke(
        {
            "purchase_items_json": json.dumps(result.get("purchase_items") or [], ensure_ascii=False),
            "receipt_total": str(result.get("receipt_total") or ""),
        },
        config,
    )
    result["receipt_sum_validation"] = json.loads(tool_output)
    return result


async def node_extract_receipt_parts(state: AgentState, config: RunnableConfig) -> dict:
    debug_event("node_enter", node="extract_receipt_parts")
    analysis_text = state.get("analysis_text", "").strip()
    fallback_purchase_datetime = str(
        state.get("purchase_datetime")
        or (state.get("metadata") or {}).get("request_received_at")
        or ""
    )
    debug_event("receipt_text", node="extract_receipt_parts", text_preview=preview_text(analysis_text))
    if not analysis_text:
        return receipt_parts_result_to_state(
            ReceiptParts(purchase_items=[ReceiptItem(name="Текст покупки не найден")]),
            attempts=0,
            source_lines=get_source_lines(state),
            fallback_purchase_datetime=fallback_purchase_datetime,
        )

    llm_registry = get_llm_registry(config)
    prompt_spec = get_prompt_spec("extract_receipt_parts_with_pattern" if state.get("receipt_structure") else "extract_receipt_parts")
    llm = llm_registry.get(prompt_spec.profile) if prompt_spec.profile else llm_registry.by_power("fast")
    validation_error = ""
    raw_response = ""

    for attempt in range(1, 3):
        messages = [
            SystemMessage(content=prompt_spec.prompt),
            HumanMessage(content=build_receipt_parts_user_message(state, validation_error, raw_response)),
        ]
        llm_kwargs = prompt_spec.invocation_kwargs()
        debug_event(
            "llm_call",
            node="extract_receipt_parts",
            profile=llm.profile,
            model=llm.model_name,
            attempt=attempt,
            prompt=prompt_spec.prompt,
            user_message=messages[-1].content,
            llm_kwargs=llm_kwargs,
        )
        response = await ainvoke_plain_with_server_log(
            llm,
            "extract_receipt_parts",
            messages,
            attempt=attempt,
            **llm_kwargs,
        )
        raw_response = message_content_to_text(response.content).strip()
        debug_event("llm_response", node="extract_receipt_parts", attempt=attempt, response=raw_response)

        try:
            if not raw_response:
                raise ValueError(empty_llm_response_error(response))
            receipt_parts = ReceiptParts.model_validate(extract_json_object(raw_response))
            debug_event("validation_ok", node="extract_receipt_parts", attempt=attempt, parsed=receipt_parts.model_dump())
            result = receipt_parts_result_to_state(
                receipt_parts,
                attempts=attempt,
                source_lines=get_source_lines(state),
                fallback_purchase_datetime=fallback_purchase_datetime,
            )
            return await _apply_validation_tool(result, config)
        except (ValueError, ValidationError) as exc:
            validation_error = str(exc)
            debug_event("validation_error", node="extract_receipt_parts", attempt=attempt, error=validation_error)

    fallback = ReceiptParts(
        purchase_items=[ReceiptItem(name="Не удалось надежно извлечь список покупок")],
        additional_details=f"LLM returned invalid receipt JSON after retry: {validation_error[:180]}",
    )
    result = receipt_parts_result_to_state(
        fallback,
        attempts=2,
        source_lines=get_source_lines(state),
        fallback_purchase_datetime=fallback_purchase_datetime,
    )
    return await _apply_validation_tool(result, config)


def route_after_extract_receipt_parts(state: AgentState) -> str:
    if feedback_replay_active(state):
        debug_event("route", node="extract_receipt_parts", selected="feedback_replay_router")
        return "feedback_replay_router"
    debug_event("route", node="extract_receipt_parts", selected="normalize_product_names")
    return "normalize_product_names"
