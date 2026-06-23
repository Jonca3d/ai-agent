from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

DEFAULT_CATEGORIES_PATH = Path(__file__).resolve().parents[2] / "config" / "expense_categories.yaml"
FALLBACK_CATEGORY_ID = "other"
PROMPT_EXAMPLE_LIMIT = 3


@dataclass(frozen=True)
class ExpenseCategory:
    id: str
    name: str
    description: str
    examples: list[str]


def _parse_category(raw: dict[str, Any]) -> ExpenseCategory:
    category_id = str(raw.get("id") or "").strip()
    name = str(raw.get("name") or "").strip()
    description = str(raw.get("description") or "").strip()
    examples = [str(example).strip() for example in raw.get("examples") or [] if str(example).strip()]
    if not category_id or not name:
        raise ValueError("Each expense category must have non-empty id and name.")
    return ExpenseCategory(
        id=category_id,
        name=name,
        description=description,
        examples=examples,
    )


@lru_cache(maxsize=4)
def load_expense_categories(path: str | None = None) -> tuple[ExpenseCategory, ...]:
    categories_path = Path(path) if path else DEFAULT_CATEGORIES_PATH
    payload = yaml.safe_load(categories_path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("Expense categories YAML must be a mapping with a categories list.")

    raw_categories = payload.get("categories")
    if not isinstance(raw_categories, list) or not raw_categories:
        raise ValueError("Expense categories YAML must contain a non-empty categories list.")

    categories = [_parse_category(item) for item in raw_categories]
    ids = [category.id for category in categories]
    if len(ids) != len(set(ids)):
        raise ValueError("Expense category ids must be unique.")
    if FALLBACK_CATEGORY_ID not in ids:
        raise ValueError(f"Expense categories must include fallback id '{FALLBACK_CATEGORY_ID}'.")

    return tuple(categories)


def category_by_id(categories: tuple[ExpenseCategory, ...] | list[ExpenseCategory] | None = None) -> dict[str, ExpenseCategory]:
    items = categories or load_expense_categories()
    return {category.id: category for category in items}


def categories_for_prompt(categories: tuple[ExpenseCategory, ...] | list[ExpenseCategory] | None = None) -> list[dict[str, Any]]:
    items = categories or load_expense_categories()
    return [
        {
            "id": category.id,
            "name": category.name,
            "description": category.description,
            "examples": category.examples[:PROMPT_EXAMPLE_LIMIT],
        }
        for category in items
    ]


def resolve_category_name(category_id: str, categories: dict[str, ExpenseCategory] | None = None) -> str:
    lookup = categories or category_by_id()
    category = lookup.get(category_id) or lookup[FALLBACK_CATEGORY_ID]
    return category.name
