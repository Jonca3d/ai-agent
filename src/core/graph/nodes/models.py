from typing import Literal

from pydantic import BaseModel, Field


class InitialPurchaseAnalysis(BaseModel):
    probability: float = Field(ge=0.0, le=1.0)
    comment: str = Field(min_length=1, max_length=500)


class ReceiptItem(BaseModel):
    name: str = Field(min_length=1)
    quantity: float | None = None
    unit: str | None = None
    unit_price: str | None = None
    price: str | None = None
    source_lines: list[int] | None = None
    source_text: str | None = None


class ReceiptParts(BaseModel):
    purchase_datetime: str | None = None
    purchase_datetime_source_lines: list[int] | None = None
    purchase_datetime_source_text: str | None = None
    store_name: str | None = None
    store_name_source_lines: list[int] | None = None
    store_name_source_text: str | None = None
    purchase_items: list[ReceiptItem] = Field(min_length=1)
    receipt_total: str | None = None
    receipt_total_source_lines: list[int] | None = None
    receipt_total_source_text: str | None = None
    store_details: str | None = None
    additional_details: str | None = None


class ReceiptStructure(BaseModel):
    merchant_name: str | None = None
    structure_description: str = Field(min_length=1)
    extraction_prompt: str = Field(min_length=1)
    validation_rules: list[str] = Field(default_factory=list)
    ignore_rules: list[str] = Field(default_factory=list)
    multi_line_item_rules: list[str] = Field(default_factory=list)
    confidence: float = Field(ge=0.0, le=1.0)


class ProductNameNormalization(BaseModel):
    index: int = Field(ge=0)
    normalized_name: str = Field(min_length=1)
    confidence: float = Field(ge=0.0, le=1.0)
    issue_types: list[str] = Field(default_factory=list)
    changed: bool


class ProductNamesNormalizationResult(BaseModel):
    items: list[ProductNameNormalization] = Field(min_length=1)


class PurchaseItemCategory(BaseModel):
    index: int = Field(ge=0)
    category_id: str = Field(min_length=1)
    confidence: float = Field(ge=0.0, le=1.0)
    reason: str | None = None


class PurchaseItemsCategorizationResult(BaseModel):
    items: list[PurchaseItemCategory] = Field(min_length=1)


HitlFeedbackTaskType = Literal[
    "structure_correction",
    "item_name_correction",
    "item_category_correction",
]


class HitlFeedbackTask(BaseModel):
    task_type: HitlFeedbackTaskType
    raw_fragment: str = Field(min_length=1)
    item_index: int | None = Field(default=None, ge=0)
    item_name_hint: str | None = None
    desired_value: str | None = None
    confidence: float = Field(ge=0.0, le=1.0)
    ambiguous: bool = False


class HitlFeedbackParseResult(BaseModel):
    tasks: list[HitlFeedbackTask] = Field(default_factory=list)
