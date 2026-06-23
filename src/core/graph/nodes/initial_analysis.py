from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.runnables import RunnableConfig
from pydantic import ValidationError

from src.core.debug import debug_event
from src.core.llm import get_llm_registry
from src.core.prompts import get_prompt_spec

from ..state import AgentState
from .constants import PURCHASE_CONFIDENCE_THRESHOLD
from .helpers import (
    analysis_result_to_state,
    build_analysis_text,
    build_analysis_user_message,
    extract_json_object,
    preview_text,
)
from .llm import ainvoke_plain_with_server_log, empty_llm_response_error, message_content_to_text
from .models import InitialPurchaseAnalysis


async def node_initial_analysis(state: AgentState, config: RunnableConfig) -> dict:
    debug_event("node_enter", node="initial_analysis")
    analysis_text = build_analysis_text(state)
    debug_event("analysis_text", node="initial_analysis", text_preview=preview_text(analysis_text))

    extraction_error = (state.get("extraction_error") or "").strip()
    if extraction_error:
        return analysis_result_to_state(
            InitialPurchaseAnalysis(
                probability=0.0,
                comment=f"Не удалось распознать текст с изображения. {extraction_error[:400]}",
            ),
            attempts=0,
            analysis_text=analysis_text,
        )

    if not analysis_text:
        return analysis_result_to_state(
            InitialPurchaseAnalysis(
                probability=0.0,
                comment="No text is available for purchase analysis.",
            ),
            attempts=0,
            analysis_text=analysis_text,
        )

    llm_registry = get_llm_registry(config)
    prompt_spec = get_prompt_spec("initial_purchase_analysis")
    llm = llm_registry.get(prompt_spec.profile) if prompt_spec.profile else llm_registry.by_power("fast")
    validation_error = ""
    raw_response = ""

    for attempt in range(1, 3):
        messages = [
            SystemMessage(content=prompt_spec.prompt),
            HumanMessage(content=build_analysis_user_message(analysis_text, validation_error, raw_response)),
        ]
        llm_kwargs = prompt_spec.invocation_kwargs()
        debug_event(
            "llm_call",
            node="initial_analysis",
            profile=llm.profile,
            model=llm.model_name,
            attempt=attempt,
            prompt=prompt_spec.prompt,
            user_message=messages[-1].content,
            llm_kwargs=llm_kwargs,
        )
        response = await ainvoke_plain_with_server_log(
            llm,
            "initial_analysis",
            messages,
            attempt=attempt,
            **llm_kwargs,
        )
        raw_response = message_content_to_text(response.content).strip()
        debug_event("llm_response", node="initial_analysis", attempt=attempt, response=raw_response)
        try:
            if not raw_response:
                raise ValueError(empty_llm_response_error(response))
            analysis = InitialPurchaseAnalysis.model_validate(extract_json_object(raw_response))
            debug_event("validation_ok", node="initial_analysis", attempt=attempt, parsed=analysis.model_dump())
            return analysis_result_to_state(analysis, attempts=attempt, analysis_text=analysis_text)
        except (ValueError, ValidationError) as exc:
            validation_error = str(exc)
            debug_event("validation_error", node="initial_analysis", attempt=attempt, error=validation_error)

    return analysis_result_to_state(
        InitialPurchaseAnalysis(
            probability=0.0,
            comment=f"LLM returned invalid analysis JSON after retry: {validation_error[:180]}",
        ),
        attempts=2,
        analysis_text=analysis_text,
    )


def route_after_initial_analysis(state: AgentState) -> str:
    if state.get("purchase_probability", 0.0) >= PURCHASE_CONFIDENCE_THRESHOLD:
        debug_event("route", node="initial_analysis", selected="find_receipt_pattern", probability=state.get("purchase_probability"))
        return "find_receipt_pattern"
    debug_event("route", node="initial_analysis", selected="end", probability=state.get("purchase_probability"))
    return "end"
