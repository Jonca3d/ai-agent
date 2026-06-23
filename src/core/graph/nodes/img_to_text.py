from langchain_core.messages import HumanMessage
from langchain_core.runnables import RunnableConfig

from config.settings import settings
from src.core.debug import debug_event
from src.core.domain.models import MediaAttachment
from src.core.llm import get_llm_registry
from src.core.ocr import PaddleOCRUnavailableError, extract_lines_from_attachment
from src.core.receipt_sources import split_source_lines

from ..state import AgentState
from .helpers import attachment_debug_info, preview_text
from .llm import ainvoke_plain_with_server_log, message_content_to_text

_VISION_PROMPT = (
    "Extract all readable purchase/receipt text from this image. "
    "Return plain text only."
)


def _extract_with_paddleocr(attachment: MediaAttachment) -> dict:
    debug_event("ocr_call", node="img_to_text", engine="PaddleOCR", attachment=attachment_debug_info(attachment))
    source_lines, extracted_text = extract_lines_from_attachment(attachment)
    extracted_text = extracted_text.strip()
    if not extracted_text:
        raise ValueError("PaddleOCR returned empty text.")
    debug_event("ocr_response", node="img_to_text", engine="PaddleOCR", text_preview=preview_text(extracted_text))
    return {
        "extracted_text": extracted_text,
        "source_lines": source_lines,
        "history": ["[img_to_text] extracted text using PaddleOCR"],
    }


async def _extract_with_vision_llm(attachment: MediaAttachment, config: RunnableConfig) -> dict:
    llm_registry = get_llm_registry(config)
    llm = llm_registry.get(settings.llm_vision_profile)
    debug_event(
        "llm_call",
        node="img_to_text",
        profile=llm.profile,
        model=llm.model_name,
        prompt=_VISION_PROMPT,
    )
    response = await ainvoke_plain_with_server_log(
        llm,
        "img_to_text",
        [
            HumanMessage(
                content=[
                    {"type": "text", "text": _VISION_PROMPT},
                    {
                        "type": "image_url",
                        "image_url": {
                            "url": f"data:{attachment.mime_type};base64,{attachment.data_base64}"
                        },
                    },
                ]
            )
        ],
        max_tokens=600,
    )
    extracted_text = message_content_to_text(response.content).strip()
    debug_event("llm_response", node="img_to_text", profile=llm.profile, response=preview_text(extracted_text))
    return {
        "extracted_text": extracted_text,
        "source_lines": split_source_lines(extracted_text),
        "history": [f"[img_to_text] extracted text using {llm.profile}"],
    }


def _paddleocr_error_result(ocr_error: str, *, allow_vision_fallback: bool) -> dict | None:
    """Return None when auto mode should try vision; otherwise a failure payload."""
    if allow_vision_fallback:
        return None
    hint = (
        "Установите локальный OCR: uv sync --extra ocr. "
        "Либо задайте RECEIPT_IMAGE_ENGINE=vision и vision-модель в OPENROUTER_VISION_MODEL."
    )
    return {
        "extracted_text": "",
        "source_lines": [],
        "extraction_error": f"{hint} PaddleOCR: {ocr_error}",
        "history": ["[img_to_text] PaddleOCR extraction failed"],
    }


def _extraction_failed_result(ocr_error: str | None, llm_error: str) -> dict:
    hint = (
        "Установите локальный OCR: uv sync --extra ocr. "
        "Либо задайте vision-модель с поддержкой изображений в OPENROUTER_VISION_MODEL."
    )
    ocr_part = f"PaddleOCR: {ocr_error}" if ocr_error else "PaddleOCR: not attempted"
    return {
        "extracted_text": "",
        "source_lines": [],
        "extraction_error": f"{hint} {ocr_part}. Vision LLM: {llm_error}",
        "history": ["[img_to_text] extraction failed"],
    }


async def node_img_to_text(state: AgentState, config: RunnableConfig) -> dict:
    debug_event(
        "node_enter",
        node="img_to_text",
        attachments=[attachment_debug_info(item) for item in state.get("attachments", [])],
        metadata=state.get("metadata", {}),
    )
    metadata = state.get("metadata", {})
    metadata_text = str(metadata.get("extracted_text", "")).strip()
    if metadata_text:
        debug_event("ocr_skipped", node="img_to_text", reason="metadata.extracted_text", text_preview=preview_text(metadata_text))
        return {
            "extracted_text": metadata_text,
            "source_lines": split_source_lines(metadata_text),
            "history": ["[img_to_text] used extracted_text from metadata"],
        }

    attachments = state.get("attachments", [])
    if not attachments:
        debug_event("ocr_error", node="img_to_text", error="Image request has no attachment.")
        return {
            "extracted_text": "",
            "source_lines": [],
            "extraction_error": "Image request has no attachment.",
            "history": ["[img_to_text] no image attachment"],
        }

    attachment = attachments[0]
    engine = settings.receipt_image_engine
    debug_event("image_engine", node="img_to_text", engine=engine)

    if engine == "vision":
        try:
            return await _extract_with_vision_llm(attachment, config)
        except Exception as exc:
            llm_error = f"{type(exc).__name__}: {exc}"
            debug_event("llm_error", node="img_to_text", error=llm_error)
            return _extraction_failed_result(None, llm_error)

    ocr_error: str | None = None
    if engine in {"auto", "paddleocr"}:
        try:
            return _extract_with_paddleocr(attachment)
        except PaddleOCRUnavailableError as exc:
            ocr_error = str(exc)
            debug_event("ocr_error", node="img_to_text", engine="PaddleOCR", error=ocr_error)
        except Exception as exc:
            ocr_error = f"{type(exc).__name__}: {exc}"
            debug_event("ocr_error", node="img_to_text", engine="PaddleOCR", error=ocr_error)

        failure = _paddleocr_error_result(ocr_error or "unknown error", allow_vision_fallback=engine == "auto")
        if failure is not None:
            return failure

    try:
        result = await _extract_with_vision_llm(attachment, config)
        if engine == "auto" and ocr_error:
            result["history"] = [
                f"[img_to_text] PaddleOCR failed ({ocr_error}); extracted text using vision"
            ]
        return result
    except Exception as exc:
        llm_error = f"{type(exc).__name__}: {exc}"
        debug_event("llm_error", node="img_to_text", error=llm_error)
        return _extraction_failed_result(ocr_error, llm_error)
