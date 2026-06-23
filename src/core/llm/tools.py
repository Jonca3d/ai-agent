"""Real tools used by the receipt-parsing agent.

The three tools below replace the earlier demo tools. They are exposed as
LangChain ``@tool`` objects so they are bound to the model (and therefore
observable in LangFuse), and they are also invoked directly by graph nodes:

- ``validate_receipt_total_tool`` - deterministic computation tool.
- ``search_receipt_pattern_tool`` - retrieval against the Qdrant vector store
  (external system).
- ``save_receipt_pattern_tool`` - write into the Qdrant vector store
  (external system).
"""

import json

from langchain_core.tools import tool

from src.core.receipt_math import validate_receipt_total
from src.core.receipt_patterns import ReceiptPatternStore


@tool
def validate_receipt_total_tool(purchase_items_json: str, receipt_total: str) -> str:
    """Validate whether receipt item prices sum to the receipt total.

    Args:
        purchase_items_json: JSON array of purchase items, each with a ``price`` field.
        receipt_total: The declared receipt total as a string (may be empty).
    """
    purchase_items = json.loads(purchase_items_json)
    if not isinstance(purchase_items, list):
        raise ValueError("purchase_items_json must be a JSON array.")
    normalized_total = receipt_total or None
    return json.dumps(validate_receipt_total(purchase_items, normalized_total), ensure_ascii=False)


@tool
async def search_receipt_pattern_tool(receipt_text: str) -> str:
    """Retrieve the most similar previously confirmed receipt structure pattern.

    Performs a vector similarity search in the Qdrant collection of confirmed
    receipt patterns. Returns a JSON object with ``found`` and, when found, the
    matched ``pattern_id``, ``score`` and ``payload``.
    """
    receipt_text = (receipt_text or "").strip()
    if not receipt_text:
        return json.dumps({"found": False})

    match = await ReceiptPatternStore().find(receipt_text)
    if not match:
        return json.dumps({"found": False})

    return json.dumps(
        {
            "found": True,
            "pattern_id": match.pattern_id,
            "score": match.score,
            "payload": match.payload,
        },
        ensure_ascii=False,
    )


@tool
async def save_receipt_pattern_tool(receipt_text: str, pattern_payload_json: str) -> str:
    """Persist a user-confirmed receipt structure pattern into Qdrant for reuse.

    Args:
        receipt_text: The raw receipt text the pattern was derived from.
        pattern_payload_json: JSON object describing the receipt structure/payload.
    """
    payload = json.loads(pattern_payload_json)
    if not isinstance(payload, dict):
        raise ValueError("pattern_payload_json must be a JSON object.")
    pattern_id = await ReceiptPatternStore().save(receipt_text, payload)
    return json.dumps({"saved": pattern_id is not None, "pattern_id": pattern_id}, ensure_ascii=False)


DEFAULT_TOOLS = [
    validate_receipt_total_tool,
    search_receipt_pattern_tool,
    save_receipt_pattern_tool,
]
