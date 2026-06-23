from typing import Any

from src.core.debug import debug_event
from src.core.receipt_sources import split_source_lines

from ..state import AgentState, RequestType
from .helpers import attachment_debug_info, preview_text


def node_input(state: AgentState) -> dict:
    content_type = state.get("content_type", "text")
    request_received_at = str((state.get("metadata") or {}).get("request_received_at") or "")
    debug_event(
        "node_enter",
        node="input",
        content_type=content_type,
        input_preview=preview_text(state.get("input", "")),
        attachments=[attachment_debug_info(item) for item in state.get("attachments", [])],
        metadata=state.get("metadata", {}),
    )
    if content_type not in {"text", "image", "audio"}:
        raise ValueError(f"Unsupported content_type: {content_type}")

    result: dict[str, Any] = {
        "request_type": content_type,
        "receipt_pattern_feedback": "",
        "hitl_feedback_raw": "",
        "hitl_feedback_tasks": [],
        "hitl_feedback_queue": [],
        "hitl_feedback_context": {},
        "hitl_feedback_unresolved": [],
        "hitl_feedback_current_target": None,
        "history": [f"[input] request_type={content_type}"],
    }
    if content_type in {"text", "audio"} and request_received_at:
        result["purchase_datetime"] = request_received_at
        result["purchase_datetime_source"] = "system_now"

    text = state.get("input", "").strip()
    if content_type == "text":
        result["source_text"] = text
        result["source_lines"] = split_source_lines(text)
    elif content_type == "image":
        result["comment"] = text

    return result


def route_after_input(state: AgentState) -> RequestType:
    debug_event("route", node="input", selected=state["request_type"])
    return state["request_type"]
