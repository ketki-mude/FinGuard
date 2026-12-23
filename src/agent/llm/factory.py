"""Build the configured LLM provider."""

from __future__ import annotations

import anthropic
import openai

from agent.llm.anthropic_provider import AnthropicProvider
from agent.llm.mock import MockProvider
from agent.llm.openai_compat import GEMINI_OPENAI_BASE_URL, OpenAICompatibleProvider
from agent.llm.types import LLMProvider
from common.config import Settings
from common.types import LLMProviderName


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
    return OpenAICompatibleProvider(
        client,
        settings.effective_model,
        name=name,
        max_tokens=settings.llm_max_tokens,
        temperature=settings.llm_temperature,
    )
