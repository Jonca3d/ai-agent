"""Eval type 2: LLM-as-judge.

Runs the agent (deterministic fake LLM for reproducibility) and then asks a real
judge LLM whether the agent's final answer is correct given the input and the
expectation. Requires OPENROUTER_API_KEY; skips gracefully if unavailable.
"""

from __future__ import annotations

import asyncio
import json

from config.settings import settings
from evals.harness import make_registry, receipt_response, run_receipt_graph
from src.core.graph.nodes.helpers import extract_json_object
from src.core.llm import create_llm_registry

JUDGE_SYSTEM_PROMPT = (
    "You are a strict evaluator of a receipt-parsing agent. "
    "Given the user INPUT, the agent's FINAL ANSWER, and the EXPECTATION, decide "
    "whether the final answer satisfies the expectation. "
    'Respond with ONLY a JSON object: {"verdict": "pass" | "fail", "reason": "<short>"}.'
)

CASES = [
    {
        "id": "judge_two_items",
        "input": "Пятёрочка\nМолоко 100\nХлеб 50\nИтого 150",
        "probability": 0.95,
        "receipt_json": receipt_response("Пятёрочка", [("Молоко", "100"), ("Хлеб", "50")], "150"),
        "expectation": "Agent recognizes a purchase from store Пятёрочка with 2 items and total 150, sum check ok.",
    },
    {
        "id": "judge_non_purchase",
        "input": "Что такое LangGraph?",
        "probability": 0.05,
        "receipt_json": None,
        "expectation": "Agent concludes this is NOT a purchase and does not extract receipt items.",
    },
]


async def _judge(judge, input_text: str, final_answer: str, expectation: str) -> dict:
    messages = [
        {"role": "system", "content": JUDGE_SYSTEM_PROMPT},
        {
            "role": "user",
            "content": (
                f"INPUT:\n{input_text}\n\n"
                f"AGENT FINAL ANSWER:\n{final_answer}\n\n"
                f"EXPECTATION:\n{expectation}"
            ),
        },
    ]
    response = await judge.ainvoke_plain(messages)
    content = response.content if hasattr(response, "content") else str(response)
    try:
        return extract_json_object(content if isinstance(content, str) else str(content))
    except Exception as exc:  # noqa: BLE001
        return {"verdict": "fail", "reason": f"unparseable judge output: {exc}"}


async def run_async() -> bool:
    if not settings.openrouter_api_key:
        print("[LLM-judge] Skipped: OPENROUTER_API_KEY not configured.")
        return True

    judge = create_llm_registry().by_power("strong")
    passed = 0
    for case in CASES:
        registry = make_registry(case["probability"], case["receipt_json"])
        state = await run_receipt_graph(case["input"], registry, thread_id=f"eval-judge-{case['id']}")
        final_answer = state.get("final_answer", "")
        verdict = await _judge(judge, case["input"], final_answer, case["expectation"])
        ok = str(verdict.get("verdict", "")).lower() == "pass"
        passed += int(ok)
        print(f"[{'PASS' if ok else 'FAIL'}] {case['id']}: {verdict.get('reason', '')}")

    print(f"\nLLM-as-judge: {passed}/{len(CASES)} passed")
    return passed == len(CASES)


def run() -> bool:
    return asyncio.run(run_async())


if __name__ == "__main__":
    raise SystemExit(0 if run() else 1)
