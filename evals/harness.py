"""Shared helpers for eval-cases.

Provides a deterministic fake LLM runtime so the programmatic-assert and
tool-call evals run offline (no network, no Qdrant/Postgres). The retrieval and
save tools degrade gracefully when their backends are unavailable.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import InMemorySaver

from config.settings import settings
from src.core.graph.builder import build_graph
from src.core.llm import LLMRegistry


def _passthrough_normalize(user_message: str) -> str:
    payload = json.loads(user_message.split("Items to normalize as JSON:\n", 1)[1])
    items = [
        {
            "index": item["index"],
            "normalized_name": str(item.get("raw_name") or ""),
            "confidence": 0.99,
            "issue_types": [],
            "changed": False,
        }
        for item in payload.get("items", [])
    ]
    return json.dumps({"items": items}, ensure_ascii=False)


def _passthrough_categorize(user_message: str) -> str:
    payload = json.loads(user_message.split("Items to categorize as JSON:\n", 1)[1])
    items = [
        {
            "index": item["index"],
            "category_id": "products",
            "confidence": 0.92,
            "reason": "eval categorization",
        }
        for item in payload.get("items", [])
    ]
    return json.dumps({"items": items}, ensure_ascii=False)


DEFAULT_STRUCTURE_JSON = json.dumps(
    {
        "merchant_name": None,
        "structure_description": "eval structure",
        "extraction_prompt": "Extract purchase items from the receipt text.",
        "validation_rules": [],
        "ignore_rules": [],
        "multi_line_item_rules": [],
        "confidence": 0.9,
    },
    ensure_ascii=False,
)


@dataclass
class FakeReceiptLLM:
    """Content-aware fake LLM.

    Detects which graph node is calling by inspecting the system/user prompts and
    returns the appropriate JSON. This keeps evals deterministic regardless of
    whether the RAG pattern lookup hits (which would otherwise add or skip the
    ``describe_receipt_structure`` step).
    """

    probability: float
    receipt_json: str | None = None
    comment: str = "eval"
    structure_json: str = DEFAULT_STRUCTURE_JSON
    profile: str = "fast"
    model_name: str = "fake/fast-model"
    plain_calls: list = field(default_factory=list)

    async def ainvoke(self, messages, **kwargs):
        return AIMessage(content="")

    async def ainvoke_plain(self, messages, **kwargs):
        self.plain_calls.append((messages, kwargs))
        system_message = messages[0].content if messages else ""
        user_message = messages[-1].content if messages else ""
        system_text = system_message if isinstance(system_message, str) else ""
        user_text = user_message if isinstance(user_message, str) else ""

        if "Items to normalize as JSON" in user_text:
            return AIMessage(content=_passthrough_normalize(user_text))
        if "Items to categorize as JSON" in user_text:
            return AIMessage(content=_passthrough_categorize(user_text))
        if "structure_description" in system_text:
            return AIMessage(content=self.structure_json)
        if "purchase_items" in system_text:
            return AIMessage(content=self.receipt_json or '{"purchase_items":[]}')
        return AIMessage(
            content=json.dumps({"probability": self.probability, "comment": self.comment}, ensure_ascii=False)
        )


def make_registry(probability: float, receipt_json: str | None = None, comment: str = "eval") -> LLMRegistry:
    runtime = FakeReceiptLLM(probability=probability, receipt_json=receipt_json, comment=comment)
    return LLMRegistry(
        runtimes={
            "default": runtime,
            "fast": runtime,
            "strong": runtime,
            "receipt_extraction": runtime,
        },
        default_profile="default",
        power_routes={"fast": "fast", "strong": "strong"},
    )


def receipt_response(store_name: str, items: list[tuple[str, str]], total: str) -> str:
    purchase_items = [
        {"name": name, "quantity": 1, "unit": "шт", "unit_price": None, "price": price}
        for name, price in items
    ]
    return json.dumps(
        {
            "store_name": store_name,
            "purchase_items": purchase_items,
            "receipt_total": total,
            "store_details": None,
            "additional_details": None,
        },
        ensure_ascii=False,
    )


async def run_receipt_graph(input_text: str, registry: LLMRegistry, *, thread_id: str) -> dict[str, Any]:
    """Run the full graph to a terminal state with HITL disabled."""
    settings.receipt_pattern_hitl_enabled = False
    graph = build_graph().compile(checkpointer=InMemorySaver())
    config = {"configurable": {"thread_id": thread_id, "llm_registry": registry}}
    input_data = {"input": input_text, "content_type": "text", "attachments": [], "metadata": {}}
    return await graph.ainvoke(input_data, config)
