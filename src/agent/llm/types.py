"""Provider-neutral chat types and the LLMProvider protocol."""

from __future__ import annotations

from typing import Any, Literal, Protocol

from pydantic import BaseModel, Field

from common.trace import TokenUsage


class ToolCall(BaseModel):
    id: str
    name: str
    arguments: dict[str, Any] = Field(default_factory=dict)


class ChatMessage(BaseModel):
    """One message in the conversation. The system prompt is passed separately."""

    role: Literal["user", "assistant", "tool"]
    content: str = ""
    tool_calls: list[ToolCall] = Field(default_factory=list)  # assistant only
    tool_call_id: str | None = None  # tool only
    tool_name: str | None = None  # tool only
    is_error: bool = False  # tool only
    # assistant only: the provider's raw content blocks, replayed unchanged on the next
    # request. Claude 5.x models require their thinking blocks back exactly as returned.
    provider_content: list[dict[str, Any]] | None = None


class ToolSpec(BaseModel):
    name: str
    description: str
    input_schema: dict[str, Any]


class LLMResponse(BaseModel):
    content: str = ""  # the answer only; providers must keep thinking text out of it
    reasoning: str = ""  # thinking text: traced (masked), never shown or logged
    tool_calls: list[ToolCall] = Field(default_factory=list)
    stop_reason: str | None = None
    usage: TokenUsage = Field(default_factory=TokenUsage)
    provider_content: list[dict[str, Any]] | None = None  # see ChatMessage


class LLMError(RuntimeError):
    """The provider failed (network, auth, malformed response)."""


class LLMRateLimitError(LLMError):
    """The provider is rate limiting or overloaded; retry later."""


class LLMProvider(Protocol):
    name: str
    model: str

    async def complete(
        self, system: str, messages: list[ChatMessage], tools: list[ToolSpec]
    ) -> LLMResponse: ...
