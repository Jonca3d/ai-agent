from langgraph.types import interrupt

from config.settings import settings
from src.core.debug import debug_event

from ..state import AgentState
from .helpers import build_receipt_pattern_confirmation_question, is_positive_hitl_answer


def node_confirm_receipt_pattern(state: AgentState) -> dict:
    debug_event("node_enter", node="confirm_receipt_pattern")
    if not settings.receipt_pattern_hitl_enabled:
        debug_event("hitl_skipped", node="confirm_receipt_pattern", reason="receipt_pattern_hitl_enabled=false")
        return {
            "receipt_pattern_confirmation": "yes",
            "receipt_pattern_feedback": "",
            "hitl_feedback_raw": "",
            "hitl_feedback_tasks": [],
            "hitl_feedback_queue": [],
            "hitl_feedback_context": {},
            "hitl_feedback_unresolved": [],
            "hitl_feedback_current_target": None,
            "history": ["[confirm_receipt_pattern] skipped by settings"],
        }

    answer = interrupt(build_receipt_pattern_confirmation_question(state))
    answer_text = str(answer or "").strip()
    confirmed = is_positive_hitl_answer(answer_text)
    debug_event("hitl_response", node="confirm_receipt_pattern", answer=answer_text, confirmed=confirmed)
    return {
        "receipt_pattern_confirmation": "yes" if confirmed else "no",
        "receipt_pattern_feedback": "" if confirmed else answer_text,
        "hitl_feedback_raw": "" if confirmed else state.get("hitl_feedback_raw", ""),
        "hitl_feedback_tasks": [] if confirmed else state.get("hitl_feedback_tasks", []),
        "hitl_feedback_queue": [] if confirmed else state.get("hitl_feedback_queue", []),
        "hitl_feedback_context": {} if confirmed else state.get("hitl_feedback_context", {}),
        "hitl_feedback_unresolved": [] if confirmed else state.get("hitl_feedback_unresolved", []),
        "hitl_feedback_current_target": None,
        "history": [f"[confirm_receipt_pattern] confirmed={confirmed}"],
    }


def route_after_confirm_receipt_pattern(state: AgentState) -> str:
    if state.get("receipt_pattern_confirmation") == "yes":
        debug_event("route", node="confirm_receipt_pattern", selected="save_receipt_pattern")
        return "save_receipt_pattern"

    debug_event("route", node="confirm_receipt_pattern", selected="parse_hitl_feedback")
    return "parse_hitl_feedback"
