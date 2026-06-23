"""Local, self-hosted audio transcription client.

Designed for a Whisper backend running inside your own perimeter (no audio
leaves the local network). It targets the OpenAI-compatible endpoint
``POST {base_url}/v1/audio/transcriptions`` which is implemented by common
self-hosted servers such as ``faster-whisper-server`` and ``whisper.cpp``'s
HTTP server.

The integration is optional: it is only used when ``WHISPER_ENABLED=true``.
When disabled (the default) the audio node falls back to a transcript supplied
via message metadata, so the rest of the pipeline keeps working.
"""

from __future__ import annotations

import base64

import httpx

from config.settings import settings


class WhisperTranscriptionError(RuntimeError):
    """Raised when the local Whisper backend cannot transcribe the audio."""


class WhisperTranscriptionClient:
    def __init__(self, base_url: str | None = None, model: str | None = None, timeout: float = 120.0):
        self.base_url = (base_url or settings.whisper_base_url).rstrip("/")
        self.model = model or settings.whisper_model
        self.timeout = timeout

    async def transcribe(self, audio_bytes: bytes, *, filename: str = "audio.mp3", mime_type: str = "audio/mpeg") -> str:
        files = {"file": (filename, audio_bytes, mime_type)}
        data = {"model": self.model, "response_format": "json"}
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                response = await client.post(
                    f"{self.base_url}/v1/audio/transcriptions",
                    files=files,
                    data=data,
                )
                response.raise_for_status()
                payload = response.json()
        except Exception as exc:  # noqa: BLE001 - surfaced to the node as a typed error
            raise WhisperTranscriptionError(f"{type(exc).__name__}: {exc}") from exc

        text = payload.get("text") if isinstance(payload, dict) else None
        if not isinstance(text, str) or not text.strip():
            raise WhisperTranscriptionError("Whisper backend returned an empty transcript.")
        return text.strip()


async def transcribe_attachment(attachment) -> str:
    """Decode a base64 media attachment and transcribe it via the local backend."""
    audio_bytes = base64.b64decode(attachment.data_base64, validate=True)
    client = WhisperTranscriptionClient()
    return await client.transcribe(
        audio_bytes,
        filename=attachment.filename or "audio.mp3",
        mime_type=attachment.mime_type or "audio/mpeg",
    )
