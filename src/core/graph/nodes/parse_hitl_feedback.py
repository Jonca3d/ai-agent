import json

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.runnables import RunnableConfig
from pydantic import ValidationError

from src.core.debug import debug_event
from src.core.llm import get_llm_registry
from src.core.prompts import get_prompt_spec

from ..state import AgentState
from .helpers import (
    build_hitl_feedback_context,
    build_hitl_feedback_queue,
    format_expense_categories,
    format_name_normalizations,
    format_receipt_with_sources,
    get_source_lines,
    parse_hitl_feedback_response,
)
from .llm import ainvoke_plain_with_server_log, empty_llm_response_error, message_content_to_text


def build_parse_hitl_feedback_user_message(
    state: AgentState,
    validation_error: str,
    raw_response: str,
) -> str:
    payload = {
        "user_feedback": state.get("receipt_pattern_feedback", "").strip(),
        "receipt_structure": state.get("receipt_structure") or {},
        "numbered_source_lines": get_source_lines(state),
        "extracted_receipt_with_sources": format_receipt_with_sources(state),
        "name_normalizations": format_name_normalizations(state),
        "expense_categories": format_expense_categories(state),
        "purchase_items": state.get("purchase_items") or [],
    }
    parts: list[str] = []
    if validation_error:
        parts.append(
            "The previous response did not match the required JSON schema.\n"
            f"Validation error: {validation_error}\n"
            f"Previous response: {raw_response}"
        )
    parts.append("Parse this HITL feedback into correction tasks JSON:\n" + json.dumps(payload, ensure_ascii=False))
    return "\n\n".join(parts)


async def node_parse_hitl_feedback(state: AgentState, config: RunnableConfig) -> dict:
    debug_event("node_enter", node="parse_hitl_feedback")
    feedback = state.get("receipt_pattern_feedback", "").strip()
    if not feedback:
        return {
            "hitl_feedback_raw": "",
            "hitl_feedback_tasks": [],
            "hitl_feedback_queue": [],
            "hitl_feedback_context": {},
            "hitl_feedback_unresolved": [],
            "hitl_feedback_current_target": None,
            "history": ["[parse_hitl_feedback] skipped: empty feedback"],
        }

    llm_registry = get_llm_registry(config)
    prompt_spec = get_prompt_spec("parse_hitl_feedback")
    llm = llm_registry.get(prompt_spec.profile) if prompt_spec.profile else llm_registry.by_power("fast")
    validation_error = ""
    raw_response = ""
    parsed_tasks: list[dict] = []
    attempts = 0

    for attempt in range(1, 3):
        attempts = attempt
        messages = [
            SystemMessage(content=prompt_spec.prompt),
            HumanMessage(content=build_parse_hitl_feedback_user_message(state, validation_error, raw_response)),
        ]
        llm_kwargs = prompt_spec.invocation_kwargs()
        debug_event(
            "llm_call",
            node="parse_hitl_feedback",
            profile=llm.profile,
            model=llm.model_name,
            attempt=attempt,
            user_message=messages[-1].content,
            llm_kwargs=llm_kwargs,
        )
        response = await ainvoke_plain_with_server_log(
            llm,
            "parse_hitl_feedback",
            messages,
            attempt=attempt,
            **llm_kwargs,
        )
        raw_response = message_content_to_text(response.content).strip()
        debug_event("llm_response", node="parse_hitl_feedback", attempt=attempt, response=raw_response)
        try:
            if not raw_response:
                raise ValueError(empty_llm_response_error(response))
            result = parse_hitl_feedback_response(raw_response)
            parsed_tasks = [item.model_dump() for item in result.tasks]
            break
        except (ValueError, ValidationError) as exc:
            validation_error = str(exc)
            debug_event("validation_error", node="parse_hitl_feedback", attempt=attempt, error=validation_error)

    unresolved = [dict(task) for task in parsed_tasks if task.get("ambiguous")]
    queue = build_hitl_feedback_queue(parsed_tasks)
    context = build_hitl_feedback_context(parsed_tasks)

    if not parsed_tasks:
        unresolved.append(
            {
                "task_type": "structure_correction",
                "raw_fragment": feedback,
                "item_index": None,
                "item_name_hint": None,
                "desired_value": None,
                "confidence": 0.0,
                "ambiguous": True,
                "resolution_error": "no_tasks_parsed",
            }
        )

    return {
        "hitl_feedback_raw": feedback,
        "hitl_feedback_tasks": parsed_tasks,
        "hitl_feedback_queue": queue,
        "hitl_feedback_context": context,
        "hitl_feedback_unresolved": unresolved,
        "hitl_feedback_current_target": None,
        "history": [f"[parse_hitl_feedback] tasks={len(parsed_tasks)}, queue={len(queue)}, attempts={attempts}"],
    }
