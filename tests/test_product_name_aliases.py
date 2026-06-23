import asyncio
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from src.core.product_name_aliases import (
    ProductNameAliasMatch,
    ProductNameAliasStore,
    normalize_alias_key,
)


class ProductNameAliasTests(unittest.TestCase):
    def test_normalize_alias_key(self):
        self.assertEqual(normalize_alias_key("ШОК.БАТ.МАПС"), "шок бат мапс")
        self.assertEqual(normalize_alias_key("  КОТЛЕТЫ  "), "котлеты")

    @patch("src.core.product_name_aliases.httpx.AsyncClient")
    def test_find_exact_returns_match(self, client_cls):
        response = MagicMock()
        response.status_code = 200
        response.json.return_value = {
            "result": {
                "points": [
                    {
                        "id": "alias-1",
                        "payload": {
                            "alias_id": "alias-1",
                            "alias_key": "шок бат мапс",
                            "raw_name": "ШОК.БАТ.МАПС",
                            "normalized_name": "Шоколадный батончик MARS",
                            "issue_types": ["abbreviation", "translit"],
                        },
                    }
                ]
            }
        }
        response.raise_for_status = MagicMock()

        client = AsyncMock()
        client.__aenter__.return_value = client
        client.__aexit__.return_value = None
        client.post = AsyncMock(return_value=response)
        client_cls.return_value = client

        async def run():
            store = ProductNameAliasStore()
            return await store.find_exact("ШОК.БАТ.МАПС")

        match = asyncio.run(run())
        self.assertIsNotNone(match)
        self.assertEqual(match.match_type, "exact")
        self.assertEqual(match.payload["normalized_name"], "Шоколадный батончик MARS")

    def test_feedback_targets_names_only(self):
        from src.core.graph.nodes.helpers import feedback_targets_names_only

        self.assertTrue(feedback_targets_names_only("товар 2: неверное название"))
        self.assertFalse(feedback_targets_names_only("неверная сумма чека"))
        self.assertFalse(feedback_targets_names_only("ошибка OCR в источнике"))

    def test_feedback_targets_categories_only(self):
        from src.core.graph.nodes.helpers import feedback_targets_categories_only

        self.assertTrue(feedback_targets_categories_only("товар 2: неверная категория, должно быть транспорт"))
        self.assertTrue(feedback_targets_categories_only("категория молока должна быть продукты"))
        self.assertFalse(feedback_targets_categories_only("товар 2: неверное название"))
        self.assertFalse(feedback_targets_categories_only("неверная сумма чека"))

    def test_parse_purchase_items_categorization_response_accepts_bare_array(self):
        from src.core.graph.nodes.categorize_purchase_items import parse_purchase_items_categorization_response

        raw = """[
  {"index": 0, "category_id": "products", "confidence": 0.93, "reason": "напиток из супермаркета"}
]"""
        result = parse_purchase_items_categorization_response(raw)

        self.assertEqual(len(result.items), 1)
        self.assertEqual(result.items[0].category_id, "products")

    def test_invalid_category_id_falls_back_to_other_after_retries(self):
        from src.core.expense_categories import category_by_id
        from src.core.graph.nodes.categorize_purchase_items import apply_category
        from src.core.graph.nodes.models import PurchaseItemCategory

        item = {"name": "Milk", "price": "100"}
        categorization = PurchaseItemCategory(
            index=0,
            category_id="unknown_category",
            confidence=0.8,
            reason="bad id",
        )
        result = apply_category(item, categorization, category_by_id(), force_fallback=True)

        self.assertEqual(result["expense_category_id"], "other")
        self.assertEqual(result["expense_category_name"], "Прочее")

    def test_apply_llm_normalization_uses_normalized_name_when_changed_false(self):
        from src.core.graph.nodes.models import ProductNameNormalization
        from src.core.graph.nodes.normalize_product_names import apply_llm_normalization

        item = {"raw_name": "ШОК.БАТ.МАПС", "name": "ШОК.БАТ.МАПС", "price": "89.90"}
        normalization = ProductNameNormalization(
            index=0,
            normalized_name="Шоколадный батончик MARS",
            confidence=0.91,
            issue_types=["abbreviation", "translit"],
            changed=False,
        )

        result = apply_llm_normalization(item, normalization)

        self.assertEqual(result["name"], "Шоколадный батончик MARS")
        self.assertEqual(result["name_normalization_source"], "llm")

    def test_map_llm_normalizations_supports_one_based_indices(self):
        from src.core.graph.nodes.models import ProductNameNormalization
        from src.core.graph.nodes.normalize_product_names import map_llm_normalizations

        pending = [{"index": 0, "raw_name": "Аленка"}, {"index": 1, "raw_name": "Молоко"}]
        llm_items = [
            ProductNameNormalization(
                index=1,
                normalized_name="Шоколадка Алёнка",
                confidence=0.9,
                issue_types=["brand_only"],
                changed=True,
            ),
            ProductNameNormalization(
                index=2,
                normalized_name="Молоко 3.2%",
                confidence=0.95,
                issue_types=[],
                changed=False,
            ),
        ]

        mapped = map_llm_normalizations(pending, llm_items)

        self.assertEqual(mapped[0].normalized_name, "Шоколадка Алёнка")
        self.assertEqual(mapped[1].normalized_name, "Молоко 3.2%")

    def test_parse_product_names_normalization_response_accepts_bare_array(self):
        from src.core.graph.nodes.normalize_product_names import parse_product_names_normalization_response

        raw = """[
  {"index": 0, "normalized_name": "Салат Винегрет 180г", "confidence": 0.9, "issue_types": ["abbreviation"], "changed": true},
  {"index": 1, "normalized_name": "Котлеты из индейки 220г", "confidence": 0.95, "issue_types": ["ocr_error"], "changed": true}
]"""
        result = parse_product_names_normalization_response(raw)

        self.assertEqual(len(result.items), 2)
        self.assertEqual(result.items[0].normalized_name, "Салат Винегрет 180г")
        self.assertEqual(result.items[1].normalized_name, "Котлеты из индейки 220г")


    def test_parse_hitl_feedback_response_accepts_mixed_tasks(self):
        from src.core.graph.nodes.helpers import parse_hitl_feedback_response

        raw = """{
  "tasks": [
    {"task_type": "structure_correction", "raw_fragment": "структура чека немного не такая", "item_index": null, "item_name_hint": null, "desired_value": null, "confidence": 0.9, "ambiguous": false},
    {"task_type": "item_name_correction", "raw_fragment": "товар 1 распознан неправильно", "item_index": 0, "item_name_hint": "товар 1", "desired_value": "Молоко", "confidence": 0.92, "ambiguous": false},
    {"task_type": "item_category_correction", "raw_fragment": "товар 2 нужно отнести к другой категории", "item_index": 1, "item_name_hint": "товар 2", "desired_value": "transport", "confidence": 0.95, "ambiguous": false}
  ]
}"""

        result = parse_hitl_feedback_response(raw)

        self.assertEqual(len(result.tasks), 3)
        self.assertEqual(result.tasks[0].task_type, "structure_correction")
        self.assertEqual(result.tasks[1].item_index, 0)
        self.assertEqual(result.tasks[2].task_type, "item_category_correction")

    def test_parse_hitl_feedback_response_accepts_category_only_task(self):
        from src.core.graph.nodes.helpers import parse_hitl_feedback_response

        raw = """[
  {"task_type": "item_category_correction", "raw_fragment": "товар 2: категория должна быть транспорт", "item_index": 1, "item_name_hint": "товар 2", "desired_value": "transport", "confidence": 0.94, "ambiguous": false}
]"""

        result = parse_hitl_feedback_response(raw)

        self.assertEqual(len(result.tasks), 1)
        self.assertEqual(result.tasks[0].task_type, "item_category_correction")
        self.assertEqual(result.tasks[0].item_index, 1)

    def test_parse_hitl_feedback_response_keeps_ambiguous_task(self):
        from src.core.graph.nodes.helpers import parse_hitl_feedback_response

        raw = """{
  "tasks": [
    {"task_type": "item_name_correction", "raw_fragment": "одно название неправильно", "item_index": null, "item_name_hint": null, "desired_value": null, "confidence": 0.31, "ambiguous": true}
  ]
}"""

        result = parse_hitl_feedback_response(raw)

        self.assertEqual(len(result.tasks), 1)
        self.assertTrue(result.tasks[0].ambiguous)
        self.assertIsNone(result.tasks[0].item_index)


if __name__ == "__main__":
    unittest.main()
