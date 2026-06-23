"""Eval type 3: tool-call correctness.

Wraps the agent's real tools to record every invocation, runs a receipt through
the graph, and asserts that the expected tools were called with correct
arguments. This validates the agent's interaction with external systems
(Qdrant retrieval/save) and the deterministic validation tool.
"""

from __future__ import annotations

import json
import unittest
from unittest.mock import patch

from evals.harness import make_registry, receipt_response, run_receipt_graph


class RecordingTool:
    """Wrapper that records invocations and delegates to the real tool."""

    def __init__(self, real_tool, recorder: list, name: str):
        self._real = real_tool
        self._recorder = recorder
        self.name = name

    async def ainvoke(self, tool_input, config=None, **kwargs):
        self._recorder.append({"tool": self.name, "input": tool_input})
        return await self._real.ainvoke(tool_input, config, **kwargs)


class ToolCallEval(unittest.IsolatedAsyncioTestCase):
    async def test_expected_tools_called_with_correct_arguments(self):
        import src.core.graph.nodes.extract_receipt_parts as extract_mod
        import src.core.graph.nodes.find_receipt_pattern as find_mod
        import src.core.graph.nodes.save_receipt_pattern as save_mod

        calls: list[dict] = []
        registry = make_registry(
            0.95, receipt_response("Пятёрочка", [("Молоко", "100"), ("Хлеб", "50")], "150")
        )

        with (
            patch.object(
                find_mod,
                "search_receipt_pattern_tool",
                RecordingTool(find_mod.search_receipt_pattern_tool, calls, "search_receipt_pattern_tool"),
            ),
            patch.object(
                extract_mod,
                "validate_receipt_total_tool",
                RecordingTool(extract_mod.validate_receipt_total_tool, calls, "validate_receipt_total_tool"),
            ),
            patch.object(
                save_mod,
                "save_receipt_pattern_tool",
                RecordingTool(save_mod.save_receipt_pattern_tool, calls, "save_receipt_pattern_tool"),
            ),
        ):
            state = await run_receipt_graph(
                "Пятёрочка\nМолоко 100\nХлеб 50\nИтого 150", registry, thread_id="eval-tools-1"
            )

        called_tools = [c["tool"] for c in calls]
        self.assertIn("search_receipt_pattern_tool", called_tools)
        self.assertIn("validate_receipt_total_tool", called_tools)
        self.assertIn("save_receipt_pattern_tool", called_tools)

        # search tool receives the raw receipt text
        search_call = next(c for c in calls if c["tool"] == "search_receipt_pattern_tool")
        self.assertIn("Пятёрочка", search_call["input"]["receipt_text"])

        # validation tool receives the parsed items and the declared total
        validate_call = next(c for c in calls if c["tool"] == "validate_receipt_total_tool")
        self.assertEqual(validate_call["input"]["receipt_total"], "150")
        items = json.loads(validate_call["input"]["purchase_items_json"])
        self.assertEqual(len(items), 2)
        self.assertEqual({i["price"] for i in items}, {"100", "50"})

        # tool result is what populates the state validation outcome
        self.assertTrue(state["receipt_sum_validation"]["matches"])


def run() -> bool:
    suite = unittest.TestLoader().loadTestsFromTestCase(ToolCallEval)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    return result.wasSuccessful()


if __name__ == "__main__":
    raise SystemExit(0 if run() else 1)
