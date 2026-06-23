import json

from langchain_core.runnables import RunnableConfig

from config.settings import settings
from src.core.debug import debug_event
from src.core.llm.tools import search_receipt_pattern_tool
from src.core.receipt_patterns import extract_merchant_inn

from ..state import AgentState
from .helpers import structure_from_pattern_payload


async def node_find_receipt_pattern(state: AgentState, config: RunnableConfig) -> dict:
    debug_event("node_enter", node="find_receipt_pattern")
    analysis_text = state.get("analysis_text", "").strip()
    if not analysis_text:
        return {
            "receipt_pattern_found": False,
            "receipt_pattern_score": 0.0,
            "receipt_pattern_id": None,
            "history": ["[find_receipt_pattern] skipped: empty receipt text"],
        }

    debug_event("tool_call", node="find_receipt_pattern", tool="search_receipt_pattern_tool")
    tool_output = await search_receipt_pattern_tool.ainvoke({"receipt_text": analysis_text}, config)
    match = json.loads(tool_output)
    if not match.get("found"):
        debug_event("receipt_pattern_miss", node="find_receipt_pattern")
        return {
            "receipt_pattern_found": False,
            "receipt_pattern_score": 0.0,
            "receipt_pattern_id": None,
            "history": ["[find_receipt_pattern] no reusable pattern found"],
        }

    payload = match.get("payload") or {}
    pattern_id = match.get("pattern_id")
    score = float(match.get("score") or 0.0)
    merchant_inn = extract_merchant_inn(analysis_text)
    payload_inn = payload.get("merchant_inn")
    inn_matches = bool(merchant_inn and payload_inn and merchant_inn == payload_inn)
    accepted = score >= settings.receipt_pattern_match_threshold or inn_matches
    debug_event(
        "receipt_pattern_match",
        node="find_receipt_pattern",
        pattern_id=pattern_id,
        score=score,
        threshold=settings.receipt_pattern_match_threshold,
        merchant_inn=merchant_inn,
        payload_inn=payload_inn,
        accepted=accepted,
    )

    if not accepted:
        return {
            "receipt_pattern_found": False,
            "receipt_pattern_score": score,
            "receipt_pattern_id": pattern_id,
            "receipt_pattern_payload": payload,
            "history": [f"[find_receipt_pattern] weak match score={score:.3f}"],
        }

    structure = structure_from_pattern_payload(payload)
    return {
        "receipt_pattern_found": True,
        "receipt_pattern_score": score,
        "receipt_pattern_id": pattern_id,
        "receipt_pattern_payload": payload,
        "receipt_structure": structure.model_dump(),
        "history": [f"[find_receipt_pattern] reused pattern score={score:.3f}"],
    }


def route_after_find_receipt_pattern(state: AgentState) -> str:
    if state.get("receipt_pattern_found") and state.get("receipt_structure"):
        debug_event("route", node="find_receipt_pattern", selected="extract_receipt_parts")
        return "extract_receipt_parts"
    debug_event("route", node="find_receipt_pattern", selected="describe_receipt_structure")
    return "describe_receipt_structure"
