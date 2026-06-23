from dataclasses import dataclass
from typing import Iterable, Literal, Mapping, Sequence

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import BaseMessage
from langchain_core.runnables import Runnable
from langchain_core.tools import BaseTool
from langchain_openai import ChatOpenAI

from config.settings import Settings, settings
from .tools import DEFAULT_TOOLS

LLMPower = Literal["fast", "strong"]


@dataclass(frozen=True)
class LLMRuntime:
    """Chat model plus the tool-bound runnable used by graph nodes."""

    profile: str
    model_name: str
    model: BaseChatModel
    tools: Sequence[BaseTool]
    model_with_tools: Runnable

    async def ainvoke(self, messages: Sequence[BaseMessage] | str, **kwargs):
        return await self.model_with_tools.ainvoke(messages, **kwargs)

    def invoke(self, messages: Sequence[BaseMessage] | str, **kwargs):
        return self.model_with_tools.invoke(messages, **kwargs)

    async def ainvoke_plain(self, messages: Sequence[BaseMessage] | str, **kwargs):
        return await self.model.ainvoke(messages, **kwargs)

    def invoke_plain(self, messages: Sequence[BaseMessage] | str, **kwargs):
        return self.model.invoke(messages, **kwargs)


@dataclass(frozen=True)
class LLMRegistry:
    """Registry of model runtimes addressable by graph nodes."""

    runtimes: Mapping[str, LLMRuntime]
    default_profile: str
    power_routes: Mapping[LLMPower, str]

    def get(self, profile: str | None = None) -> LLMRuntime:
        resolved_profile = profile or self.default_profile
        try:
            return self.runtimes[resolved_profile]
        except KeyError as exc:
            available = ", ".join(sorted(self.runtimes))
            raise KeyError(f"Unknown LLM profile '{resolved_profile}'. Available profiles: {available}") from exc

    def by_power(self, power: LLMPower) -> LLMRuntime:
        return self.get(self.power_routes[power])

    @property
    def tools(self) -> Sequence[BaseTool]:
        return self.get().tools


def create_llm_runtime(
    *,
    app_settings: Settings = settings,
    extra_tools: Iterable[BaseTool] | None = None,
    profile: str = "default",
    model_name: str | None = None,
) -> LLMRuntime:
    if not app_settings.openrouter_api_key:
        raise RuntimeError("OPENROUTER_API_KEY is not configured.")

    tools = [*DEFAULT_TOOLS, *(extra_tools or [])]
    resolved_model_name = model_name or app_settings.openrouter_model
    model = ChatOpenAI(
        base_url=app_settings.openrouter_base_url,
        api_key=app_settings.openrouter_api_key,
        model=resolved_model_name,
        temperature=app_settings.llm_temperature,
    )

    return LLMRuntime(
        profile=profile,
        model_name=resolved_model_name,
        model=model,
        tools=tools,
        model_with_tools=model.bind_tools(tools),
    )


def create_llm_registry(
    *,
    app_settings: Settings = settings,
    extra_tools: Iterable[BaseTool] | None = None,
) -> LLMRegistry:
    profiles = {
        "default": app_settings.openrouter_model,
        "fast": app_settings.openrouter_fast_model,
        "strong": app_settings.openrouter_strong_model,
        app_settings.llm_vision_profile: app_settings.openrouter_vision_model,
        app_settings.llm_receipt_extraction_profile: app_settings.openrouter_receipt_extraction_model,
        **app_settings.llm_profiles,
    }

    runtimes = {
        profile: create_llm_runtime(
            app_settings=app_settings,
            extra_tools=extra_tools,
            profile=profile,
            model_name=model_name,
        )
        for profile, model_name in profiles.items()
    }

    return LLMRegistry(
        runtimes=runtimes,
        default_profile=app_settings.default_llm_profile,
        power_routes={
            "fast": app_settings.llm_fast_profile,
            "strong": app_settings.llm_strong_profile,
        },
    )


def get_llm_registry(config: dict) -> LLMRegistry:
    try:
        registry = config["configurable"]["llm_registry"]
    except KeyError as exc:
        raise RuntimeError("LLM registry is not available in graph config.") from exc

    if not isinstance(registry, LLMRegistry):
        raise TypeError("configurable.llm_registry must be an LLMRegistry instance.")
    return registry
