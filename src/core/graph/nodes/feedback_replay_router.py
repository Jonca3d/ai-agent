from src.core.debug import debug_event

from ..state import AgentState


def node_feedback_replay_router(state: AgentState) -> dict:
    queue = list(state.get("hitl_feedback_queue") or [])
    if not queue:
        debug_event("route_queue_empty", node="feedback_replay_router")
        return {
            "hitl_feedback_queue": [],
            "hitl_feedback_current_target": None,
            "history": ["[feedback_replay_router] queue empty"],
        }

    current_target = queue.pop(0)
    debug_event("route_queue_pop", node="feedback_replay_router", selected=current_target, remaining=len(queue))
    return {
        "hitl_feedback_queue": queue,
        "hitl_feedback_current_target": current_target,
        "history": [f"[feedback_replay_router] next={current_target}, remaining={len(queue)}"],
    }


def route_after_feedback_replay_router(state: AgentState) -> str:
    selected = state.get("hitl_feedback_current_target")
    if selected:
        debug_event("route", node="feedback_replay_router", selected=selected)
        return selected
    debug_event("route", node="feedback_replay_router", selected="confirm_receipt_pattern")
    return "confirm_receipt_pattern"
