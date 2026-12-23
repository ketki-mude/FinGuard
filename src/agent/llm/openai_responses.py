"""OpenAI Responses API provider, for reasoning models.

Some OpenAI reasoning models (e.g. gpt-6.2-sol) refuse function tools in Chat Completions
and reject `temperature` / `max_tokens`. This provider talks to /v1/responses instead:

- the conversation is sent statelessly (`store=False`); nothing is kept server-side
- reasoning effort goes in `reasoning.effort`; temperature is sent only when no effort
  is configured (reasoning models reject sampling parameters)
- each assistant turn's raw output items (including encrypted reasoning) are kept in
  `provider_content` and replayed unchanged, so the model keeps its reasoning across
  tool turns without server-side state
"""

from __future__ import annotations

import json
from typing import Any, cast

import openai

from agent.llm.openai_compat import parse_arguments, token_detail
from agent.llm.types import (
    ChatMessage,
    LLMError,
    LLMRateLimitError,
    LLMResponse,
    ToolCall,
    ToolSpec,
)
from common.trace import TokenUsage


def to_responses_input(messages: list[ChatMessage]) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for m in messages:
        if m.role == "user":
            items.append({"role": "user", "content": m.content})
        elif m.role == "assistant":
            if m.provider_content:
                items.extend(m.provider_content)
                continue
            if m.content:
                items.append({"role": "assistant", "content": m.content})
            items.extend(
                {
                    "type": "function_call",
                    "call_id": c.id,
                    "name": c.name,
                    "arguments": json.dumps(c.arguments),
                }
                for c in m.tool_calls
            )
        else:
            items.append(
                {"type": "function_call_output", "call_id": m.tool_call_id, "output": m.content}
            )
    return items


def to_responses_tools(tools: list[ToolSpec]) -> list[dict[str, Any]]:
    # strict=False: MCP schemas have optional parameters, which strict mode forbids.
    return [
        {
            "type": "function",
            "name": t.name,
            "description": t.description,
            "parameters": t.input_schema,
            "strict": False,
        }
        for t in tools
    ]


def parse_response(response: Any) -> LLMResponse:
    text: list[str] = []
    thoughts: list[str] = []
    calls: list[ToolCall] = []
    for item in response.output or []:
        if item.type == "message":
            text.extend(p.text for p in item.content if getattr(p, "type", "") == "output_text")
        elif item.type == "reasoning":  # readable summaries only, and only if requested
            thoughts.extend(p.text for p in getattr(item, "summary", None) or [])
        elif item.type == "function_call":
            calls.append(
                ToolCall(id=item.call_id, name=item.name, arguments=parse_arguments(item.arguments))
            )
    if response.status == "incomplete":
        details = getattr(response, "incomplete_details", None)
        stop = f"incomplete:{getattr(details, 'reason', 'unknown')}"
    else:
        stop = "tool_calls" if calls else (response.status or "completed")
    usage = response.usage
    return LLMResponse(
        content="".join(text).strip(),
        reasoning="\n".join(thoughts),
        tool_calls=calls,
        stop_reason=stop,
        usage=TokenUsage(
            input_tokens=getattr(usage, "input_tokens", 0) or 0,
            output_tokens=getattr(usage, "output_tokens", 0) or 0,  # includes reasoning
            cached_input_tokens=token_detail(usage, "input_tokens_details", "cached_tokens"),
            cache_write_tokens=token_detail(usage, "input_tokens_details", "cache_write_tokens"),
            reasoning_tokens=token_detail(usage, "output_tokens_details", "reasoning_tokens"),
        ),
        provider_content=[item.model_dump(exclude_none=True) for item in response.output or []],
    )


class OpenAIResponsesProvider:
    def __init__(
        self,
        client: openai.AsyncOpenAI,
        model: str,
        *,
        name: str = "openai",
        max_tokens: int,
        temperature: float | None,
        reasoning_effort: str | None,
    ) -> None:
        self._client = client
        self.model = model
        self.name = name
        self._max_tokens = max_tokens
        self._temperature = temperature
        self._reasoning_effort = reasoning_effort

    def _options(self) -> dict[str, Any]:
        if self._reasoning_effort is not None:
            return {
                "reasoning": {"effort": self._reasoning_effort},
                "include": ["reasoning.encrypted_content"],
            }
        if self._temperature is not None:
            return {"temperature": self._temperature}
        return {}

    async def complete(
        self, system: str, messages: list[ChatMessage], tools: list[ToolSpec]
    ) -> LLMResponse:
        try:
            response = await self._client.responses.create(
                model=self.model,
                instructions=system,
                input=cast(Any, to_responses_input(messages)),
                tools=cast(Any, to_responses_tools(tools) or openai.NOT_GIVEN),
                max_output_tokens=self._max_tokens,
                store=False,
                **self._options(),
            )
        except openai.RateLimitError as exc:
            raise LLMRateLimitError(f"{self.name} rate limit: {exc}") from exc
        except openai.APIError as exc:
            raise LLMError(f"{self.name} API error: {exc}") from exc
        return parse_response(response)
