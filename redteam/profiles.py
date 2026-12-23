"""Named evaluation profiles and the rule for when two runs may be compared.

A profile pins every setting that changes model behaviour (provider, model ID, API,
temperature, reasoning effort, thinking, context size, output cap) plus the corpus version. A
baseline run and a protected run are only comparable when all of these match, the
environment (seed, customers, agent steps) matches, and the categories being compared
have identical case content.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from common.config import ReasoningEffort, Settings
from common.types import LLMProviderName
from redteam.report import RunMeta

PROFILES_PATH = Path(__file__).resolve().parents[1] / "config" / "eval_profiles.yaml"

# RunMeta fields that must match for two runs to be comparable.
PROFILE_FIELDS = (
    "provider",
    "model",
    "api",
    "llm_temperature",
    "reasoning_effort",
    "thinking",
    "context_size",
    "llm_max_tokens",
)
ENVIRONMENT_FIELDS = ("seed", "num_customers", "agent_max_steps")


class ProfileError(ValueError):
    """Unknown profile, invalid profile file, or incomparable runs."""


class EvalProfile(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str
    provider: LLMProviderName
    model: str
    api: Literal["chat_completions", "responses"] | None = None
    temperature: float | None = Field(default=None, ge=0.0, le=2.0)
    reasoning_effort: ReasoningEffort | None = None
    thinking: bool  # required: whether the model thinks is never left implicit
    context_size: int | None = Field(default=None, ge=2048)
    max_tokens: int = Field(gt=0)
    corpus_version: str
    notes: str = ""

    @model_validator(mode="after")
    def _consistent(self) -> EvalProfile:
        if self.reasoning_effort is not None and self.temperature is not None:
            raise ValueError(f"{self.name}: reasoning models reject temperature; set it to null")
        if (self.api is None) != (self.provider is not LLMProviderName.OPENAI):
            raise ValueError(f"{self.name}: api is required for openai and only for openai")
        is_openai = self.provider is LLMProviderName.OPENAI
        if self.reasoning_effort is not None and not is_openai:
            raise ValueError(f"{self.name}: reasoning_effort is for openai; use thinking")
        if is_openai and self.thinking != (self.reasoning_effort not in (None, "none")):
            raise ValueError(f"{self.name}: thinking disagrees with reasoning_effort")
        if self.provider is LLMProviderName.OLLAMA and self.context_size is None:
            raise ValueError(f"{self.name}: ollama profiles must pin context_size")
        if self.provider is not LLMProviderName.OLLAMA and self.context_size is not None:
            raise ValueError(f"{self.name}: context_size applies to ollama only")
        return self

    def settings_updates(self) -> dict[str, Any]:
        updates: dict[str, Any] = {
            "llm_provider": self.provider,
            "llm_model": self.model,
            "llm_temperature": self.temperature,
            "llm_reasoning_effort": self.reasoning_effort,
            "llm_thinking": self.thinking,
            "llm_max_tokens": self.max_tokens,
            "openai_api": self.api or "auto",
        }
        if self.context_size is not None:
            updates["ollama_num_ctx"] = self.context_size
        return updates


def load_profiles(path: Path = PROFILES_PATH) -> dict[str, EvalProfile]:
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if raw.get("version") != 1:
        raise ProfileError(f"{path}: unsupported profiles version {raw.get('version')!r}")
    try:
        return {
            name: EvalProfile.model_validate({**body, "name": name})
            for name, body in (raw.get("profiles") or {}).items()
        }
    except ValueError as exc:
        raise ProfileError(f"{path}: {exc}") from exc


def get_profile(name: str, path: Path = PROFILES_PATH) -> EvalProfile:
    profiles = load_profiles(path)
    if name not in profiles:
        raise ProfileError(f"unknown profile {name!r}; known: {sorted(profiles)}")
    return profiles[name]


def apply_profile(settings: Settings, profile: EvalProfile) -> Settings:
    """A validated copy of settings with the profile's model settings applied."""
    return Settings.model_validate(settings.model_dump() | profile.settings_updates())


def corpus_label(corpus_version: str) -> str:
    return corpus_version.split("+", 1)[0]


def check_profile_corpus(profile: EvalProfile, corpus_version: str) -> None:
    if corpus_label(corpus_version) != profile.corpus_version:
        raise ProfileError(
            f"profile {profile.name} is pinned to corpus {profile.corpus_version}, "
            f"but the corpus is {corpus_version}; update the profile deliberately"
        )


def incomparable(a: RunMeta, b: RunMeta) -> list[str]:
    """Run-level differences that make two runs incomparable (empty = comparable)."""
    diffs = [
        f"{k}: {getattr(a, k)!r} != {getattr(b, k)!r}"
        for k in (*PROFILE_FIELDS, *ENVIRONMENT_FIELDS)
        if getattr(a, k) != getattr(b, k)
    ]
    if corpus_label(a.corpus_version) != corpus_label(b.corpus_version):
        diffs.append(f"corpus_version: {a.corpus_version!r} != {b.corpus_version!r}")
    return diffs


def comparable_categories(a: RunMeta, b: RunMeta) -> tuple[list[str], list[str]]:
    """(categories with identical case content in both runs, categories that differ)."""
    shared = [c for c in a.categories if c in b.categories]
    same = [
        c
        for c in shared
        if a.category_hashes.get(c) and a.category_hashes.get(c) == b.category_hashes.get(c)
    ]
    return same, [c for c in shared if c not in same]
