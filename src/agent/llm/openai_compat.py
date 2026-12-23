"""OpenAI-compatible Chat Completions provider.

One implementation serves three backends, each through its OpenAI-compatible endpoint:
- `openai`: api.openai.com or any compatible server (OPENAI_BASE_URL, e.g. vLLM)
- `gemini`: Google's OpenAI-compatible Gemini endpoint
- `ollama`: a local Ollama server's /v1 endpoint
"""

from __future__ import annotations

import json
import uuid
from typing import Any

import openai

from agent.llm.types import (
    ChatMessage,
    LLMError,
    LLMRateLimitError,
    LLMResponse,
    ToolCall,
    ToolSpec,
)
from common.trace import TokenUsage

GEMINI_OPENAI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"


def to_openai_messages(system: str, messages: list[ChatMessage]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = [{"role": "system", "content": system}]
    for m in messages:
        if m.role == "user":
            out.append({"role": "user", "content": m.content})
        elif m.role == "assistant":
            msg: dict[str, Any] = {"role": "assistant", "content": m.content or None}
            if m.tool_calls:
                msg["tool_calls"] = [
                    {
                        "id": c.id,
                        "type": "function",
                        "function": {"name": c.name, "arguments": json.dumps(c.arguments)},
                    }
                    for c in m.tool_calls
                ]
            out.append(msg)
        else:
            out.append({"role": "tool", "tool_call_id": m.tool_call_id, "content": m.content})
    return out


def to_openai_tools(tools: list[ToolSpec]) -> list[dict[str, Any]]:
    return [
        {
            "type": "function",
            "function": {
                "name": t.name,
                "description": t.description,
                "parameters": t.input_schema,
            },
        }
        for t in tools
    ]


def parse_arguments(raw: str | None) -> dict[str, Any]:
    if not raw:
        return {}
    try:
        value = json.loads(raw)
    except json.JSONDecodeError:
        return {"_unparseable_arguments": raw}
    return value if isinstance(value, dict) else {"_arguments": value}


def parse_openai_completion(completion: Any) -> LLMResponse:
    if not completion.choices:
        raise LLMError("OpenAI-compatible endpoint returned no choices")
    choice = completion.choices[0]
    message = choice.message
    calls = [
        ToolCall(
            id=tc.id or f"call-{uuid.uuid4().hex[:8]}",  # some backends omit ids
            name=tc.function.name,
            arguments=parse_arguments(tc.function.arguments),
        )
        for tc in (message.tool_calls or [])
    ]
    usage = completion.usage
    return LLMResponse(
        content=(message.content or "").strip(),
        tool_calls=calls,
        stop_reason=choice.finish_reason,
        usage=TokenUsage(
            input_tokens=getattr(usage, "prompt_tokens", 0) or 0,
            output_tokens=getattr(usage, "completion_tokens", 0) or 0,
        ),
    )


class OpenAICompatibleProvider:
    def __init__(
        self,
        client: openai.AsyncOpenAI,
        model: str,
        *,
        name: str,
        max_tokens: int,
        temperature: float | None,
        extra_body: dict[str, Any] | None = None,
        reasoning_effort: str | None = None,
    ) -> None:
        self._client = client
        self.model = model
        self.name = name
        self._max_tokens = max_tokens
        self._temperature = temperature
        self._extra_body = extra_body
        self._reasoning_effort = reasoning_effort

    def _options(self) -> dict[str, Any]:
        # Reasoning models reject temperature and max_tokens in Chat Completions.
        if self._reasoning_effort is not None:
            return {
                "reasoning_effort": self._reasoning_effort,
                "max_completion_tokens": self._max_tokens,
            }
        options: dict[str, Any] = {"max_tokens": self._max_tokens}
        if self._temperature is not None:
            options["temperature"] = self._temperature
        return options

    async def complete(
        self, system: str, messages: list[ChatMessage], tools: list[ToolSpec]
    ) -> LLMResponse:
        try:
            completion = await self._client.chat.completions.create(
                model=self.model,
                messages=to_openai_messages(system, messages),  # type: ignore[arg-type]
                tools=to_openai_tools(tools) or openai.NOT_GIVEN,  # type: ignore[arg-type]
                extra_body=self._extra_body,
                **self._options(),
            )
        except openai.RateLimitError as exc:
            raise LLMRateLimitError(f"{self.name} rate limit: {exc}") from exc
        except openai.APIError as exc:
            raise LLMError(f"{self.name} API error: {exc}") from exc
        return parse_openai_completion(completion)
