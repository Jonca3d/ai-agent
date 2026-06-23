from langchain_core.runnables import RunnableConfig

from config.settings import settings
from src.core.audio_transcription import WhisperTranscriptionError, transcribe_attachment
from src.core.debug import debug_event
from src.core.receipt_sources import split_source_lines

from ..state import AgentState
from .helpers import attachment_debug_info, preview_text


async def node_audio_to_text(state: AgentState, config: RunnableConfig) -> dict:
    debug_event(
        "node_enter",
        node="audio_to_text",
        attachments=[attachment_debug_info(item) for item in state.get("attachments", [])],
        metadata=state.get("metadata", {}),
    )
    metadata = state.get("metadata", {})
    transcript = str(metadata.get("transcript", metadata.get("extracted_text", ""))).strip()
    if transcript:
        debug_event("audio_transcript", node="audio_to_text", source="metadata", text_preview=preview_text(transcript))
        return {
            "extracted_text": transcript,
            "source_lines": split_source_lines(transcript),
            "history": ["[audio_to_text] used transcript from metadata"],
        }

    attachments = state.get("attachments", [])
    if settings.whisper_enabled and attachments:
        attachment = attachments[0]
        try:
            debug_event(
                "audio_transcribe_call",
                node="audio_to_text",
                backend="whisper",
                model=settings.whisper_model,
                attachment=attachment_debug_info(attachment),
            )
            transcript = await transcribe_attachment(attachment)
            debug_event("audio_transcript", node="audio_to_text", source="whisper", text_preview=preview_text(transcript))
            return {
                "extracted_text": transcript,
                "source_lines": split_source_lines(transcript),
                "history": ["[audio_to_text] transcribed audio using local Whisper backend"],
            }
        except WhisperTranscriptionError as exc:
            debug_event("audio_transcribe_error", node="audio_to_text", backend="whisper", error=str(exc))
            return {
                "extracted_text": "",
                "source_lines": [],
                "extraction_error": f"Whisper transcription failed: {exc}",
                "history": ["[audio_to_text] whisper backend error"],
            }

    debug_event("audio_transcript_missing", node="audio_to_text")
    return {
        "extracted_text": "",
        "source_lines": [],
        "extraction_error": (
            "Audio transcription backend is disabled (WHISPER_ENABLED=false) and no transcript was provided."
        ),
        "history": ["[audio_to_text] transcription backend disabled"],
    }
