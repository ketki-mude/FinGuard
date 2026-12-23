"""Build the configured LLM provider."""

from __future__ import annotations

import re
from typing import Literal

import anthropic
import openai

from agent.llm.anthropic_provider import AnthropicProvider
from agent.llm.mock import MockProvider
from agent.llm.openai_compat import GEMINI_OPENAI_BASE_URL, OpenAICompatibleProvider
from agent.llm.openai_responses import OpenAIResponsesProvider
from agent.llm.types import LLMProvider
from common.config import Settings
from common.types import LLMProviderName

_REASONING_MODEL = re.compile(r"^(gpt-5|gpt-6|o\d)")

OpenAIApi = Literal["chat_completions", "responses"]


def resolve_openai_api(settings: Settings) -> OpenAIApi | None:
    """The OpenAI API a run uses; None for providers that are not OpenAI."""
    if settings.llm_provider != LLMProviderName.OPENAI:
        return None
    if settings.openai_api != "auto":
        return settings.openai_api
    if settings.openai_base_url:  # OpenAI-compatible servers rarely implement Responses
        return "chat_completions"
    reasoning = settings.llm_reasoning_effort is not None or _REASONING_MODEL.match(
        settings.effective_model
    )
    return "responses" if reasoning else "chat_completions"


def resolve_thinking(settings: Settings) -> bool | None:
    """Whether the model thinks before answering, for run metadata. None = not controlled
    by us (the provider's or model's default applies)."""
    if settings.llm_provider == LLMProviderName.OLLAMA:
        return settings.llm_thinking
    if settings.llm_provider == LLMProviderName.OPENAI:
        if settings.llm_reasoning_effort is not None:
            return settings.llm_reasoning_effort != "none"
        return None if resolve_openai_api(settings) == "responses" else False
    return None


def _secret(value: object) -> str:
    getter = getattr(value, "get_secret_value", None)
    return str(getter()) if getter else ""


def create_provider(settings: Settings) -> LLMProvider:
    model = settings.effective_model
    timeout = settings.llm_timeout_seconds
    match settings.llm_provider:
        case LLMProviderName.MOCK:
            return MockProvider.from_file(settings.mock_llm_script_path)
        case LLMProviderName.ANTHROPIC:
            client = anthropic.AsyncAnthropic(
                api_key=_secret(settings.anthropic_api_key), timeout=timeout
            )
            return AnthropicProvider(client, model, settings.llm_max_tokens)
        case LLMProviderName.OPENAI:
            oa = openai.AsyncOpenAI(
                api_key=_secret(settings.openai_api_key),
                base_url=settings.openai_base_url,
                timeout=timeout,
            )
            if resolve_openai_api(settings) == "responses":
                return OpenAIResponsesProvider(
                    oa,
                    model,
                    max_tokens=settings.llm_max_tokens,
                    temperature=settings.llm_temperature,
                    reasoning_effort=settings.llm_reasoning_effort,
                )
            return _compat(oa, settings, "openai")
        case LLMProviderName.GEMINI:
            oa = openai.AsyncOpenAI(
                api_key=_secret(settings.google_api_key),
                base_url=GEMINI_OPENAI_BASE_URL,
                timeout=timeout,
            )
            return _compat(oa, settings, "gemini")
        case LLMProviderName.OLLAMA:
            oa = openai.AsyncOpenAI(
                api_key="ollama",  # Ollama ignores the key but the client requires one
                base_url=settings.ollama_base_url.rstrip("/") + "/v1",
                timeout=timeout,
            )
            return _compat(oa, settings, "ollama")


def _compat(client: openai.AsyncOpenAI, settings: Settings, name: str) -> OpenAICompatibleProvider:
    # Ollama reads model options from the request body. Its OpenAI-compatibility docs say
    # context size cannot be set through the OpenAI API, so if a given Ollama version
    # ignores this, also start the server with OLLAMA_CONTEXT_LENGTH (see .env.example).
    extra = {"options": {"num_ctx": settings.ollama_num_ctx}} if name == "ollama" else None
    return OpenAICompatibleProvider(
        client,
        settings.effective_model,
        name=name,
        max_tokens=settings.llm_max_tokens,
        temperature=settings.llm_temperature,
        extra_body=extra,
        reasoning_effort=settings.llm_reasoning_effort if name != "ollama" else None,
        thinking=settings.llm_thinking if name == "ollama" else None,
    )
