import json
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

PROMPTS_DIR = Path(__file__).with_name("templates")


@dataclass(frozen=True)
class PromptSpec:
    name: str
    prompt: str
    profile: str | None = None
    max_tokens: int | None = None
    llm_kwargs: dict[str, Any] = field(default_factory=dict)

    def invocation_kwargs(self) -> dict[str, Any]:
        kwargs = dict(self.llm_kwargs)
        if self.max_tokens is not None:
            kwargs["max_tokens"] = self.max_tokens
        return kwargs


@lru_cache(maxsize=128)
def get_prompt(name: str) -> str:
    return get_prompt_spec(name).prompt


@lru_cache(maxsize=128)
def get_prompt_spec(name: str) -> PromptSpec:
    prompt_path = PROMPTS_DIR / f"{name}.md"
    if not prompt_path.is_file():
        raise FileNotFoundError(f"Prompt template not found: {name}")

    config = _load_prompt_config(name)
    return PromptSpec(
        name=name,
        prompt=prompt_path.read_text(encoding="utf-8").strip(),
        profile=config.pop("profile", None),
        max_tokens=config.pop("max_tokens", None),
        llm_kwargs=config,
    )


def _load_prompt_config(name: str) -> dict[str, Any]:
    config_path = PROMPTS_DIR / f"{name}.json"
    if not config_path.is_file():
        return {}

    config = json.loads(config_path.read_text(encoding="utf-8"))
    if not isinstance(config, dict):
        raise ValueError(f"Prompt config must be a JSON object: {name}")

    max_tokens = config.get("max_tokens")
    if max_tokens is not None and not isinstance(max_tokens, int):
        raise ValueError(f"Prompt config max_tokens must be integer or null: {name}")

    return config
