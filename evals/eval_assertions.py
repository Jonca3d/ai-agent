"""Eval type 1: programmatic assertions.

Deterministic checks on the graph output: store name, item count, totals, and
the receipt-sum validation. Runs offline with a fake LLM.
"""

from __future__ import annotations

import unittest

from evals.harness import make_registry, receipt_response, run_receipt_graph


class ProgrammaticAssertEval(unittest.IsolatedAsyncioTestCase):
    async def test_two_item_receipt_structure(self):
        registry = make_registry(
            0.95, receipt_response("Пятёрочка", [("Молоко", "100"), ("Хлеб", "50")], "150")
        )
        state = await run_receipt_graph(
            "Пятёрочка\nМолоко 100\nХлеб 50\nИтого 150", registry, thread_id="eval-assert-1"
        )

        self.assertEqual(state["store_name"], "Пятёрочка")
        self.assertEqual(len(state["purchase_items"]), 2)
        self.assertEqual(state["receipt_total"], "150")
        self.assertTrue(state["receipt_sum_validation"]["matches"])

    async def test_sum_mismatch_is_detected(self):
        registry = make_registry(
            0.9, receipt_response("Магнит", [("Чай", "150"), ("Сахар", "80")], "999")
        )
        state = await run_receipt_graph(
            "Магнит\nЧай 150\nСахар 80\nИтого 999", registry, thread_id="eval-assert-2"
        )

        self.assertFalse(state["receipt_sum_validation"]["matches"])
        self.assertEqual(state["receipt_sum_validation"]["calculated_total"], "230.00")

    async def test_non_purchase_ends_without_items(self):
        registry = make_registry(0.05, comment="general question")
        state = await run_receipt_graph("Что такое LangGraph?", registry, thread_id="eval-assert-3")

        self.assertLess(state["purchase_probability"], 0.5)
        self.assertNotIn("purchase_items", state)


def run() -> bool:
    suite = unittest.TestLoader().loadTestsFromTestCase(ProgrammaticAssertEval)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    return result.wasSuccessful()


if __name__ == "__main__":
    raise SystemExit(0 if run() else 1)
