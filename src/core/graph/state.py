from operator import add
from typing import Annotated, Literal, NotRequired, TypedDict

from src.core.domain.models import ContentType, MediaAttachment


RequestType = Literal["text", "image", "audio"]


class AgentState(TypedDict):
    input: str
    content_type: NotRequired[ContentType]
    attachments: NotRequired[list[MediaAttachment]]
    metadata: NotRequired[dict]
    history: Annotated[list[str], add]
    request_type: NotRequired[RequestType]
    source_text: NotRequired[str]
    comment: NotRequired[str]
    extracted_text: NotRequired[str]
    source_lines: NotRequired[list[str]]
    extraction_error: NotRequired[str]
    analysis_text: NotRequired[str]
    purchase_probability: NotRequired[float]
    analysis_comment: NotRequired[str]
    analysis_attempts: NotRequired[int]
    purchase_datetime: NotRequired[str]
    purchase_datetime_source: NotRequired[str]
    store_name: NotRequired[str | None]
    purchase_items: NotRequired[list[dict]]
    receipt_total: NotRequired[str | None]
    store_details: NotRequired[str | None]
    additional_details: NotRequired[str | None]
    receipt_parts_attempts: NotRequired[int]
    receipt_sum_validation: NotRequired[dict]
    receipt_pattern_found: NotRequired[bool]
    receipt_pattern_score: NotRequired[float]
    receipt_pattern_id: NotRequired[str | None]
    receipt_pattern_payload: NotRequired[dict]
    receipt_structure: NotRequired[dict]
    receipt_structure_attempts: NotRequired[int]
    receipt_pattern_confirmation: NotRequired[str]
    receipt_pattern_feedback: NotRequired[str]
    hitl_feedback_raw: NotRequired[str]
    hitl_feedback_tasks: NotRequired[list[dict]]
    hitl_feedback_queue: NotRequired[list[str]]
    hitl_feedback_context: NotRequired[dict]
    hitl_feedback_unresolved: NotRequired[list[dict]]
    hitl_feedback_current_target: NotRequired[str | None]
    receipt_pattern_saved: NotRequired[bool]
    name_normalization_attempts: NotRequired[int]
    expense_categorization_attempts: NotRequired[int]
    name_aliases_saved: NotRequired[bool]
    final_answer: NotRequired[str]
