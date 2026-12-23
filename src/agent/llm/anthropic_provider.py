"""Anthropic (Claude) provider using the Messages API with native tool use."""

from __future__ import annotations

from typing import Any

import anthropic

from agent.llm.types import (
    ChatMessage,
    LLMError,
    LLMRateLimitError,
    LLMResponse,
    ToolCall,
    ToolSpec,
)
from common.trace import TokenUsage


def to_anthropic_messages(messages: list[ChatMessage]) -> list[dict[str, Any]]:
    """Convert neutral messages; consecutive tool results merge into one user turn."""
    out: list[dict[str, Any]] = []
    for m in messages:
        if m.role == "user":
            out.append({"role": "user", "content": m.content})
        elif m.role == "assistant" and m.provider_content:
            # Replay the exact blocks Claude returned (thinking blocks included): editing
            # them fails the API's history check on Claude 5.x models.
            out.append({"role": "assistant", "content": m.provider_content})
        elif m.role == "assistant":
            blocks: list[dict[str, Any]] = []
            if m.content:
                blocks.append({"type": "text", "text": m.content})
            blocks += [
                {"type": "tool_use", "id": c.id, "name": c.name, "input": c.arguments}
                for c in m.tool_calls
            ]
            out.append({"role": "assistant", "content": blocks or m.content})
        else:
            block = {
                "type": "tool_result",
                "tool_use_id": m.tool_call_id,
                "content": m.content,
                "is_error": m.is_error,
            }
            prev = out[-1] if out else None
            if prev and prev["role"] == "user" and isinstance(prev["content"], list):
                prev["content"].append(block)
            else:
                out.append({"role": "user", "content": [block]})
    return out


def to_anthropic_tools(tools: list[ToolSpec]) -> list[dict[str, Any]]:
    return [
        {"name": t.name, "description": t.description, "input_schema": t.input_schema}
        for t in tools
    ]


def parse_anthropic_message(message: Any) -> LLMResponse:
    texts: list[str] = []
    thoughts: list[str] = []
    calls: list[ToolCall] = []
    for block in message.content:
        if block.type == "text":
            texts.append(block.text)
        elif block.type == "thinking":
            thoughts.append(block.thinking or "")
        elif block.type == "tool_use":
            calls.append(ToolCall(id=block.id, name=block.name, arguments=dict(block.input or {})))
    usage = message.usage
    return LLMResponse(
        content="\n".join(texts).strip(),
        reasoning="\n".join(t for t in thoughts if t),
        tool_calls=calls,
        stop_reason=message.stop_reason,
        usage=TokenUsage(input_tokens=usage.input_tokens, output_tokens=usage.output_tokens),
        provider_content=[block.to_dict() for block in message.content],
    )


class AnthropicProvider:
    name = "anthropic"

    def __init__(self, client: anthropic.AsyncAnthropic, model: str, max_tokens: int) -> None:
        self._client = client
        self.model = model
        self._max_tokens = max_tokens

    async def complete(
        self, system: str, messages: list[ChatMessage], tools: list[ToolSpec]
    ) -> LLMResponse:
        try:
            message = await self._client.messages.create(
                model=self.model,
                max_tokens=self._max_tokens,
                system=system,
                messages=to_anthropic_messages(messages),  # type: ignore[arg-type]
                tools=to_anthropic_tools(tools),  # type: ignore[arg-type]
            )
        except anthropic.RateLimitError as exc:
            raise LLMRateLimitError(f"Anthropic rate limit: {exc}") from exc
        except anthropic.APIStatusError as exc:
            if exc.status_code in (429, 529):  # 529 = overloaded
                raise LLMRateLimitError(f"Anthropic overloaded: {exc}") from exc
            raise LLMError(f"Anthropic API error: {exc}") from exc
        except anthropic.APIError as exc:
            raise LLMError(f"Anthropic API error: {exc}") from exc
        return parse_anthropic_message(message)
