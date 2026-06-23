from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.runnables import RunnableConfig
from pydantic import ValidationError

from src.core.debug import debug_event
from src.core.llm import get_llm_registry
from src.core.prompts import get_prompt_spec

from ..state import AgentState
from .helpers import build_structure_user_message, extract_json_object
from .llm import ainvoke_plain_with_server_log, empty_llm_response_error, message_content_to_text
from .models import ReceiptStructure


async def node_describe_receipt_structure(state: AgentState, config: RunnableConfig) -> dict:
    debug_event("node_enter", node="describe_receipt_structure")
    analysis_text = state.get("analysis_text", "").strip()
    if not analysis_text:
        fallback = ReceiptStructure(
            structure_description="Receipt text is empty.",
            extraction_prompt="Return an empty extraction result because receipt text is empty.",
            confidence=0.0,
        )
        return {
            "receipt_structure": fallback.model_dump(),
            "receipt_structure_attempts": 0,
            "history": ["[describe_receipt_structure] skipped: empty receipt text"],
        }

    llm_registry = get_llm_registry(config)
    prompt_spec = get_prompt_spec("describe_receipt_structure")
    llm = llm_registry.get(prompt_spec.profile) if prompt_spec.profile else llm_registry.by_power("strong")
    validation_error = ""
    raw_response = ""

    for attempt in range(1, 3):
        messages = [
            SystemMessage(content=prompt_spec.prompt),
            HumanMessage(content=build_structure_user_message(state, validation_error, raw_response)),
        ]
        llm_kwargs = prompt_spec.invocation_kwargs()
        debug_event(
            "llm_call",
            node="describe_receipt_structure",
            profile=llm.profile,
            model=llm.model_name,
            attempt=attempt,
            prompt=prompt_spec.prompt,
            user_message=messages[-1].content,
            llm_kwargs=llm_kwargs,
        )
        response = await ainvoke_plain_with_server_log(
            llm,
            "describe_receipt_structure",
            messages,
            attempt=attempt,
            **llm_kwargs,
        )
        raw_response = message_content_to_text(response.content).strip()
        debug_event("llm_response", node="describe_receipt_structure", attempt=attempt, response=raw_response)
        try:
            if not raw_response:
                raise ValueError(empty_llm_response_error(response))
            structure = ReceiptStructure.model_validate(extract_json_object(raw_response))
            debug_event("validation_ok", node="describe_receipt_structure", attempt=attempt, parsed=structure.model_dump())
            return {
                "receipt_structure": structure.model_dump(),
                "receipt_structure_attempts": attempt,
                "history": [f"[describe_receipt_structure] confidence={structure.confidence:.2f}, attempts={attempt}"],
            }
        except (ValueError, ValidationError) as exc:
            validation_error = str(exc)
            debug_event("validation_error", node="describe_receipt_structure", attempt=attempt, error=validation_error)

    fallback = ReceiptStructure(
        structure_description=f"Failed to validate generated receipt structure: {validation_error[:180]}",
        extraction_prompt=(
            "Extract purchase items conservatively. Merge multi-line product names when a line has no price "
            "and the next line completes the same item. Ignore service and total lines."
        ),
        validation_rules=["purchase_items must not be empty", "service lines must not be included as purchases"],
        confidence=0.2,
    )
    return {
        "receipt_structure": fallback.model_dump(),
        "receipt_structure_attempts": 2,
        "history": ["[describe_receipt_structure] used fallback structure"],
    }
