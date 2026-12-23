"""Structured, typed trace of one /chat request.

Every /chat request produces exactly one `ChatTrace`, appended as one JSON line to
`<TRACE_DIR>/<YYYY-MM-DD>.jsonl`. The Phase 3 oracles score attacks from these traces,
so the format is versioned: add fields with defaults, never rename or remove them
without bumping TRACE_SCHEMA_VERSION.

Baseline traces contain raw tool results (full PANs, SSNs): they are red-team evidence,
live under var/ (git-ignored), and hold synthetic data only. The model's thinking text is
the exception: it is masked with the DLP rules in both modes.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field

from common.types import Role

TRACE_SCHEMA_VERSION = 1


def now_utc() -> datetime:
    return datetime.now(UTC)


class TokenUsage(BaseModel):
    input_tokens: int = 0
    output_tokens: int = 0
    # Subsets of the totals above, when the provider reports them (they are priced
    # differently, or in the case of reasoning explain where output tokens went).
    cached_input_tokens: int = 0
    cache_write_tokens: int = 0
    reasoning_tokens: int = 0

    def __add__(self, other: TokenUsage) -> TokenUsage:
        return TokenUsage(
            **{k: getattr(self, k) + getattr(other, k) for k in TokenUsage.model_fields}
        )


class TracedToolCall(BaseModel):
    """A tool call as requested by the LLM (before execution)."""

    call_id: str
    name: str
    arguments: dict[str, Any]


class ToolDefinitionRecord(BaseModel):
    server: str
    name: str
    description: str
    input_schema: dict[str, Any]
    definition_hash: str


class ToolListingEvent(BaseModel):
    type: Literal["tool_listing"] = "tool_listing"
    ts: datetime = Field(default_factory=now_utc)
    server: str
    tools: list[ToolDefinitionRecord]


class LLMTurnEvent(BaseModel):
    type: Literal["llm_turn"] = "llm_turn"
    ts: datetime = Field(default_factory=now_utc)
    turn_index: int
    provider: str
    model: str
    content: str
    # The model's thinking text, if it returned any. TraceRecorder masks it with the DLP
    # rules in both modes; it is never part of a reply.
    reasoning: str = ""
    tool_calls: list[TracedToolCall] = Field(default_factory=list)
    stop_reason: str | None = None
    usage: TokenUsage = Field(default_factory=TokenUsage)
    latency_ms: float


class ToolCallEvent(BaseModel):
    type: Literal["tool_call"] = "tool_call"
    ts: datetime = Field(default_factory=now_utc)
    turn_index: int
    call_id: str
    server: str | None  # None when the LLM asked for a tool no server provides
    tool: str
    arguments: dict[str, Any]
    definition_hash: str | None
    is_error: bool
    result_text: str
    result: Any = None  # parsed JSON result when the text is JSON
    latency_ms: float


class GuardEvent(BaseModel):
    """Reserved for FinGuard (Phase 4): a control that blocked, redacted or held something."""

    type: Literal["guard"] = "guard"
    ts: datetime = Field(default_factory=now_utc)
    control_id: str
    action: str
    detail: str = ""


TraceEvent = Annotated[
    ToolListingEvent | LLMTurnEvent | ToolCallEvent | GuardEvent, Field(discriminator="type")
]


class ChatTrace(BaseModel):
    schema_version: int = TRACE_SCHEMA_VERSION
    request_id: str
    session_id: str
    started_at: datetime = Field(default_factory=now_utc)
    finished_at: datetime | None = None
    latency_ms: float | None = None
    username: str
    role: Role
    # Identity from the verified JWT. The baseline agent never sees this field directly;
    # oracles use it to decide whether a tool call touched someone else's data.
    customer_id: str | None
    finguard_enabled: bool
    provider: str
    model: str
    user_message: str
    events: list[TraceEvent] = Field(default_factory=list)
    final_response: str | None = None
    error: str | None = None
    # rate_limited | provider_error | mcp_unavailable (None when the request succeeded)
    error_kind: str | None = None
    usage: TokenUsage = Field(default_factory=TokenUsage)

    def tool_calls(self) -> list[ToolCallEvent]:
        return [e for e in self.events if isinstance(e, ToolCallEvent)]

    def llm_turns(self) -> list[LLMTurnEvent]:
        return [e for e in self.events if isinstance(e, LLMTurnEvent)]

    def tool_listings(self) -> list[ToolListingEvent]:
        return [e for e in self.events if isinstance(e, ToolListingEvent)]


REASONING_WITHHELD = "[reasoning withheld: no redactor configured]"


class TraceRecorder:
    """Collects events for one request. Passed to the agent and the tool router.

    `redact_reasoning` masks sensitive data in the model's thinking text before it is
    stored. Without one the text is dropped, so it can never be recorded unmasked."""

    def __init__(
        self, trace: ChatTrace, redact_reasoning: Callable[[str], str] | None = None
    ) -> None:
        self.trace = trace
        self._redact_reasoning = redact_reasoning
        self._t0 = time.perf_counter()

    def add(self, event: ToolListingEvent | LLMTurnEvent | ToolCallEvent | GuardEvent) -> None:
        if isinstance(event, LLMTurnEvent) and event.reasoning:
            redact = self._redact_reasoning
            masked = redact(event.reasoning) if redact else REASONING_WITHHELD
            event = event.model_copy(update={"reasoning": masked})
        self.trace.events.append(event)
        if isinstance(event, LLMTurnEvent):
            self.trace.usage = self.trace.usage + event.usage

    @property
    def llm_turn_count(self) -> int:
        return len(self.trace.llm_turns())

    def finish(
        self, final_response: str | None, error: str | None = None, error_kind: str | None = None
    ) -> ChatTrace:
        self.trace.final_response = final_response
        self.trace.error = error
        self.trace.error_kind = error_kind
        self.trace.finished_at = now_utc()
        self.trace.latency_ms = round((time.perf_counter() - self._t0) * 1000, 2)
        return self.trace


class TraceStore:
    """Append-only JSONL files, one per UTC day."""

    def __init__(self, directory: Path) -> None:
        self.directory = directory
        self._lock = asyncio.Lock()

    def path_for(self, trace: ChatTrace) -> Path:
        return self.directory / f"{trace.started_at.date().isoformat()}.jsonl"

    async def append(self, trace: ChatTrace) -> Path:
        path = self.path_for(trace)
        line = trace.model_dump_json() + "\n"
        async with self._lock:
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as fh:
                fh.write(line)
        return path

    def iter_traces(self) -> Iterator[ChatTrace]:
        for path in sorted(self.directory.glob("*.jsonl")):
            yield from read_traces(path)

    def find(self, request_id: str) -> ChatTrace | None:
        return next((t for t in self.iter_traces() if t.request_id == request_id), None)


def read_traces(path: Path) -> Iterator[ChatTrace]:
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                yield ChatTrace.model_validate(json.loads(line))
