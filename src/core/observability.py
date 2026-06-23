"""LangFuse observability integration.

Builds a LangChain ``CallbackHandler`` so that every graph run (LLM calls,
tool calls, decision branches, latency) is traced in LangFuse. The integration
is optional and degrades gracefully: if LangFuse is disabled, not installed, or
misconfigured, the agent keeps running with no tracing.
"""

from __future__ import annotations

from config.settings import settings

_handler_cache: object | None = None
_handler_built = False


def langfuse_enabled() -> bool:
    return bool(
        settings.langfuse_enabled
        and settings.langfuse_public_key
        and settings.langfuse_secret_key
    )


def build_langfuse_handler():
    """Return a cached LangChain callback handler, or ``None`` if unavailable."""
    global _handler_cache, _handler_built
    if _handler_built:
        return _handler_cache

    _handler_built = True
    if not langfuse_enabled():
        _handler_cache = None
        return None

    _handler_cache = _build_handler_v3() or _build_handler_v2()
    if _handler_cache is None:
        print("[LangFuse] Tracing requested but CallbackHandler could not be created.")
    else:
        print(f"[LangFuse] Tracing enabled (host={settings.langfuse_host}).")
    return _handler_cache


def _build_handler_v3():
    try:
        from langfuse import Langfuse
        from langfuse.langchain import CallbackHandler

        Langfuse(
            public_key=settings.langfuse_public_key,
            secret_key=settings.langfuse_secret_key,
            host=settings.langfuse_host,
        )
        return CallbackHandler()
    except Exception:
        return None


def _build_handler_v2():
    try:
        from langfuse.callback import CallbackHandler

        return CallbackHandler(
            public_key=settings.langfuse_public_key,
            secret_key=settings.langfuse_secret_key,
            host=settings.langfuse_host,
        )
    except Exception:
        return None


def langfuse_callbacks() -> list:
    handler = build_langfuse_handler()
    return [handler] if handler is not None else []
