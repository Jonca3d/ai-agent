import unittest

from src.core.receipt_math import validate_receipt_total
from src.core.receipt_sources import (
    enrich_purchase_item,
    enrich_receipt_extraction,
    format_numbered_source_text,
    fuzzy_find_source_lines,
    resolve_text_from_lines,
    sources_match,
)


class ReceiptSourcesTests(unittest.TestCase):
    def test_format_numbered_source_text(self):
        lines = ["ПЯТЁРОЧКА", "Молоко 3.2%", "89.90"]
        formatted = format_numbered_source_text(lines)
        self.assertEqual(formatted, "[L001] ПЯТЁРОЧКА\n[L002] Молоко 3.2%\n[L003] 89.90")

    def test_resolve_text_from_lines(self):
        lines = ["Store ABC", "Milk 100", "Total 150"]
        self.assertEqual(resolve_text_from_lines([1], lines), "Store ABC")
        self.assertEqual(resolve_text_from_lines([2, 3], lines), "Milk 100\nTotal 150")

    def test_sources_match_allows_substring(self):
        self.assertTrue(sources_match("Milk 100", "Milk 100\nTotal 150"))
        self.assertFalse(sources_match("Bread 50", "Milk 100"))

    def test_fuzzy_find_source_lines_by_name_and_price(self):
        lines = ["Store ABC", "Milk 100", "Bread 50", "Total 150"]
        matched_lines, matched_text = fuzzy_find_source_lines("Milk", "100", lines)
        self.assertEqual(matched_lines, [2])
        self.assertEqual(matched_text, "Milk 100")

    def test_enrich_purchase_item_resolves_missing_source_text(self):
        lines = ["Milk 100", "Bread 50"]
        enriched = enrich_purchase_item(
            {"name": "Milk", "price": "100", "source_lines": [1]},
            lines,
        )
        self.assertEqual(enriched["source_text"], "Milk 100")
        self.assertFalse(enriched["source_mismatch"])

    def test_enrich_purchase_item_fuzzy_fallback(self):
        lines = ["Milk 100", "Bread 50"]
        enriched = enrich_purchase_item({"name": "Bread", "price": "50"}, lines)
        self.assertEqual(enriched["source_lines"], [2])
        self.assertEqual(enriched["source_text"], "Bread 50")

    def test_enrich_receipt_extraction_marks_mismatch(self):
        lines = ["Milk 100", "Bread 50"]
        enriched = enrich_receipt_extraction(
            store_name="Store ABC",
            store_name_source_lines=[1],
            store_name_source_text="Wrong store",
            purchase_items=[{"name": "Milk", "price": "100", "source_lines": [1], "source_text": "Milk 100"}],
            receipt_total="150",
            receipt_total_source_lines=None,
            receipt_total_source_text=None,
            ocr_lines=lines,
        )
        self.assertTrue(enriched["store_name_source_mismatch"])
        self.assertFalse(enriched["purchase_items"][0]["source_mismatch"])

    def test_validate_receipt_total_ignores_source_fields(self):
        items = [
            {
                "name": "Milk",
                "price": "100",
                "source_lines": [1],
                "source_text": "Milk 100",
                "source_mismatch": False,
            },
            {
                "name": "Bread",
                "price": "50",
                "source_text": "Bread 50",
            },
        ]
        result = validate_receipt_total(items, "150")
        self.assertTrue(result["matches"])


if __name__ == "__main__":
    unittest.main()
