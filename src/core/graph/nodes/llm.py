from typing import Any

from langchain_core.messages import AIMessage

from config.settings import settings


def message_content_to_text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict) and "text" in item:
                parts.append(str(item["text"]))
        return "\n".join(parts).strip()
    return str(content)


def empty_llm_response_error(response) -> str:
    metadata = getattr(response, "response_metadata", {}) or {}
    usage = getattr(response, "usage_metadata", {}) or {}
    finish_reason = metadata.get("finish_reason")
    model_name = metadata.get("model_name")
    return (
        "LLM returned empty content"
        f"; model={model_name}"
        f"; finish_reason={finish_reason}"
        f"; usage={usage}"
    )


async def ainvoke_plain_with_server_log(llm, node: str, messages, attempt: int | None = None, **kwargs):
    attempt_text = f", attempt={attempt}" if attempt is not None else ""
    print(
        f"[LLM] Отправлен запрос в LLM: node={node}, "
        f"profile={llm.profile}, model={llm.model_name}{attempt_text}, kwargs={kwargs}"
    )
    if settings.debug and hasattr(getattr(llm, "model", None), "astream"):
        return await astream_plain_with_server_log(llm, node, messages, attempt, **kwargs)
    if settings.debug:
        print(
            f"[LLM stream] Стриминг недоступен для runtime: node={node}, "
            f"profile={llm.profile}, model={llm.model_name}{attempt_text}; fallback=ainvoke"
        )

    try:
        response = await llm.ainvoke_plain(messages, **kwargs)
    except Exception as exc:
        print(
            f"[LLM] Ошибка ответа от LLM: node={node}, "
            f"profile={llm.profile}, model={llm.model_name}{attempt_text}, "
            f"error={type(exc).__name__}: {exc}"
        )
        raise

    content = message_content_to_text(getattr(response, "content", ""))
    print(
        f"[LLM] Ответ от LLM получен: node={node}, "
        f"profile={llm.profile}, model={llm.model_name}{attempt_text}, "
        f"content_length={len(content)}"
    )
    return response


async def astream_plain_with_server_log(llm, node: str, messages, attempt: int | None = None, **kwargs):
    attempt_text = f", attempt={attempt}" if attempt is not None else ""
    print(
        f"[LLM stream] Стриминг включен: node={node}, "
        f"profile={llm.profile}, model={llm.model_name}{attempt_text}"
    )
    content_parts: list[str] = []
    reasoning_parts: list[str] = []
    response_metadata: dict[str, Any] = {}
    usage_metadata: dict[str, Any] = {}
    additional_kwargs: dict[str, Any] = {}

    try:
        async for chunk in llm.model.astream(messages, **kwargs):
            chunk_content = message_content_to_text(getattr(chunk, "content", ""))
            reasoning_content = extract_reasoning_content(chunk)

            if reasoning_content:
                if not reasoning_parts:
                    print("[LLM reasoning] ", end="", flush=True)
                print(reasoning_content, end="", flush=True)
                reasoning_parts.append(reasoning_content)

            if chunk_content:
                if not content_parts:
                    if reasoning_parts:
                        print(flush=True)
                    print("[LLM tokens] ", end="", flush=True)
                print(chunk_content, end="", flush=True)
                content_parts.append(chunk_content)

            response_metadata.update(getattr(chunk, "response_metadata", {}) or {})
            usage_metadata.update(getattr(chunk, "usage_metadata", {}) or {})
            additional_kwargs.update(getattr(chunk, "additional_kwargs", {}) or {})
    except Exception as exc:
        print(
            f"\n[LLM stream] Ошибка стриминга LLM: node={node}, "
            f"profile={llm.profile}, model={llm.model_name}{attempt_text}, "
            f"error={type(exc).__name__}: {exc}"
        )
        raise

    if content_parts or reasoning_parts:
        print(flush=True)

    content = "".join(content_parts)
    print(
        f"[LLM] Ответ от LLM получен: node={node}, "
        f"profile={llm.profile}, model={llm.model_name}{attempt_text}, "
        f"content_length={len(content)}, reasoning_length={sum(len(part) for part in reasoning_parts)}"
    )
    return AIMessage(
        content=content,
        additional_kwargs=additional_kwargs,
        response_metadata=response_metadata,
        usage_metadata=usage_metadata or None,
    )


def extract_reasoning_content(chunk) -> str:
    candidates = []
    additional_kwargs = getattr(chunk, "additional_kwargs", {}) or {}
    response_metadata = getattr(chunk, "response_metadata", {}) or {}

    for container in (additional_kwargs, response_metadata):
        for key in ("reasoning", "reasoning_content", "reasoning_details"):
            value = container.get(key)
            if value:
                candidates.append(value)

    return "\n".join(message_content_to_text(value) for value in candidates if value).strip()
