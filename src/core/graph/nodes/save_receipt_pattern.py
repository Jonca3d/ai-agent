import json

from langchain_core.runnables import RunnableConfig

from src.core.debug import debug_event
from src.core.llm.tools import save_receipt_pattern_tool
from src.core.product_name_aliases import ProductNameAliasStore

from ..state import AgentState
from .helpers import build_final_receipt_answer, pattern_payload_from_state


async def save_confirmed_name_aliases(state: AgentState) -> tuple[int, bool]:
    alias_store = ProductNameAliasStore()
    saved_count = 0
    for item in state.get("purchase_items") or []:
        raw_name = str(item.get("raw_name") or "").strip()
        normalized_name = str(item.get("name") or "").strip()
        if not raw_name or not normalized_name or raw_name == normalized_name:
            continue
        alias_id = await alias_store.save(
            raw_name,
            normalized_name,
            issue_types=list(item.get("name_issue_types") or []),
            confirmed_by_user=True,
        )
        if alias_id is not None:
            saved_count += 1
    return saved_count, saved_count > 0


async def node_save_receipt_pattern(state: AgentState, config: RunnableConfig) -> dict:
    debug_event("node_enter", node="save_receipt_pattern")
    analysis_text = state.get("analysis_text", "").strip()
    structure = state.get("receipt_structure") or {}
    if not analysis_text or not structure:
        aliases_saved_count, aliases_saved = await save_confirmed_name_aliases(state)
        return {
            "receipt_pattern_saved": False,
            "name_aliases_saved": aliases_saved,
            "history": [
                "[save_receipt_pattern] skipped: missing text or structure",
                f"[save_receipt_pattern] name_aliases_saved={aliases_saved_count}",
            ],
        }

    payload = pattern_payload_from_state(state)
    debug_event("tool_call", node="save_receipt_pattern", tool="save_receipt_pattern_tool")
    tool_output = await save_receipt_pattern_tool.ainvoke(
        {
            "receipt_text": analysis_text,
            "pattern_payload_json": json.dumps(payload, ensure_ascii=False, default=str),
        },
        config,
    )
    save_result = json.loads(tool_output)
    pattern_id = save_result.get("pattern_id")
    saved = bool(save_result.get("saved"))
    aliases_saved_count, aliases_saved = await save_confirmed_name_aliases(state)
    debug_event(
        "receipt_pattern_saved",
        node="save_receipt_pattern",
        saved=saved,
        pattern_id=pattern_id,
        name_aliases_saved=aliases_saved_count,
    )
    return {
        "receipt_pattern_saved": saved,
        "receipt_pattern_id": pattern_id or state.get("receipt_pattern_id"),
        "name_aliases_saved": aliases_saved,
        "final_answer": (
            f"Purchase datetime: {state.get('purchase_datetime') or '(missing)'}. "
            f"{build_final_receipt_answer(state, pattern_saved=saved, aliases_saved=aliases_saved)}"
        ),
        "history": [
            f"[save_receipt_pattern] saved={saved}",
            f"[save_receipt_pattern] name_aliases_saved={aliases_saved_count}",
        ],
    }
