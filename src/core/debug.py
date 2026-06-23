from typing import Any

from langgraph.config import get_stream_writer

from config.settings import settings


def debug_event(event: str, **payload: Any) -> None:
    """Emit a LangGraph custom stream event when DEBUG mode is enabled."""
    if not settings.debug:
        return

    try:
        writer = get_stream_writer()
    except RuntimeError:
        return

    writer(
        {
            "event": "debug",
            "debug_event": event,
            **payload,
        }
    )
