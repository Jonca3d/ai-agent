"""Benchmark runner for the receipt-parsing agent.

Runs every case in ``dataset.jsonl`` through the real LangGraph agent and
reports success rate plus latency percentiles. HITL is disabled so each run
reaches a terminal state automatically.

Usage:
    python -m benchmark.run_benchmark
    python -m benchmark.run_benchmark --output benchmark/results.json

Requirements:
    - OPENROUTER_API_KEY configured in .env (LLM calls are real).
    - Qdrant / Ollama are optional: the retrieval/save tools degrade gracefully.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import time
from pathlib import Path
from statistics import median
from typing import Any

from langgraph.checkpoint.memory import InMemorySaver

from config.settings import settings
from src.core.graph.builder import build_graph
from src.core.graph.nodes.constants import PURCHASE_CONFIDENCE_THRESHOLD
from src.core.llm import create_llm_registry

DATASET_PATH = Path(__file__).with_name("dataset.jsonl")


def load_dataset(path: Path = DATASET_PATH) -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            cases.append(json.loads(line))
    return cases


def _is_predicted_purchase(state: dict[str, Any]) -> bool:
    probability = float(state.get("purchase_probability") or 0.0)
    has_items = bool(state.get("purchase_items"))
    return probability >= PURCHASE_CONFIDENCE_THRESHOLD and has_items


def evaluate_case(case: dict[str, Any], state: dict[str, Any]) -> tuple[bool, list[str]]:
    expected = case.get("expected", {})
    failures: list[str] = []
    predicted_purchase = _is_predicted_purchase(state)

    if not expected.get("is_purchase", True):
        if predicted_purchase:
            failures.append("expected non-purchase but agent extracted purchase items")
        return (not failures), failures

    if not predicted_purchase:
        failures.append("expected purchase but agent did not extract purchase items")
        return False, failures

    items = state.get("purchase_items") or []
    store_name = str(state.get("store_name") or "")

    store_contains = expected.get("store_contains")
    if store_contains and store_contains.lower() not in store_name.lower():
        failures.append(f"store '{store_name}' does not contain '{store_contains}'")

    min_items = expected.get("min_items")
    if min_items is not None and len(items) < min_items:
        failures.append(f"items={len(items)} < min_items={min_items}")

    receipt_total = expected.get("receipt_total")
    if receipt_total is not None:
        actual_total = str(state.get("receipt_total") or "").strip()
        if receipt_total.strip() not in actual_total:
            failures.append(f"total '{actual_total}' != expected '{receipt_total}'")

    sum_matches = expected.get("sum_matches")
    if sum_matches is not None:
        actual_match = bool((state.get("receipt_sum_validation") or {}).get("matches"))
        if actual_match != sum_matches:
            failures.append(f"sum_matches={actual_match} != expected {sum_matches}")

    return (not failures), failures


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = max(0, min(len(ordered) - 1, int(round((pct / 100) * (len(ordered) - 1)))))
    return ordered[index]


async def run_case(graph, registry, case: dict[str, Any]) -> dict[str, Any]:
    thread_id = f"bench-{case['id']}"
    config = {"configurable": {"thread_id": thread_id, "llm_registry": registry}}
    input_data = {
        "input": case.get("input", ""),
        "content_type": case.get("content_type", "text"),
        "attachments": [],
        "metadata": dict(case.get("metadata") or {}),
    }

    started = time.perf_counter()
    error: str | None = None
    state: dict[str, Any] = {}
    try:
        state = await graph.ainvoke(input_data, config)
    except Exception as exc:  # noqa: BLE001 - benchmark records, does not crash
        error = f"{type(exc).__name__}: {exc}"
    latency = time.perf_counter() - started

    if error is not None:
        return {"id": case["id"], "success": False, "latency": latency, "failures": [error]}

    success, failures = evaluate_case(case, state)
    return {"id": case["id"], "success": success, "latency": latency, "failures": failures}


async def run_benchmark(output: Path | None = None) -> dict[str, Any]:
    if not settings.openrouter_api_key:
        raise RuntimeError("OPENROUTER_API_KEY is not configured; cannot run benchmark.")

    # Disable HITL so each case runs to a terminal state without interruption.
    settings.receipt_pattern_hitl_enabled = False

    registry = create_llm_registry()
    graph = build_graph().compile(checkpointer=InMemorySaver())

    cases = load_dataset()
    results = [await run_case(graph, registry, case) for case in cases]

    latencies = [r["latency"] for r in results]
    passed = sum(1 for r in results if r["success"])
    summary = {
        "total": len(results),
        "passed": passed,
        "success_rate": round(passed / len(results), 4) if results else 0.0,
        "latency_p50": round(median(latencies), 3) if latencies else 0.0,
        "latency_p95": round(_percentile(latencies, 95), 3) if latencies else 0.0,
        "results": results,
    }

    _print_report(summary)
    if output is not None:
        output.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\nSaved detailed results to {output}")
    return summary


def _print_report(summary: dict[str, Any]) -> None:
    print("\n=== Receipt Agent Benchmark ===")
    for result in summary["results"]:
        status = "PASS" if result["success"] else "FAIL"
        detail = "" if result["success"] else f"  -> {'; '.join(result['failures'])}"
        print(f"[{status}] {result['id']} ({result['latency']:.2f}s){detail}")
    print("-" * 40)
    print(f"Success rate : {summary['success_rate'] * 100:.1f}% ({summary['passed']}/{summary['total']})")
    print(f"Latency p50  : {summary['latency_p50']:.2f}s")
    print(f"Latency p95  : {summary['latency_p95']:.2f}s")


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the receipt agent benchmark.")
    parser.add_argument("--output", type=Path, default=None, help="Optional path to write JSON results.")
    args = parser.parse_args()
    asyncio.run(run_benchmark(args.output))


if __name__ == "__main__":
    main()
