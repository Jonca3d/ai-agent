import unittest

from src.core.expense_categories import (
    FALLBACK_CATEGORY_ID,
    categories_for_prompt,
    category_by_id,
    load_expense_categories,
)


class ExpenseCategoriesTests(unittest.TestCase):
    def test_load_expense_categories_returns_unique_ids(self):
        categories = load_expense_categories()
        self.assertGreaterEqual(len(categories), 2)
        ids = [category.id for category in categories]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertIn(FALLBACK_CATEGORY_ID, ids)

    def test_category_by_id_lookup(self):
        lookup = category_by_id()
        self.assertIn("products", lookup)
        self.assertEqual(lookup["products"].name, "Продукты")

    def test_categories_for_prompt_is_compact(self):
        categories = load_expense_categories()
        prompt_items = categories_for_prompt(categories)
        self.assertEqual(len(prompt_items), len(categories))
        first = prompt_items[0]
        self.assertIn("id", first)
        self.assertIn("name", first)
        self.assertIn("description", first)
        self.assertLessEqual(len(first["examples"]), 3)


if __name__ == "__main__":
    unittest.main()
