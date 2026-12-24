"""Chat orchestration for POST /chat: session, agent run, guards, trace."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from agent.graph import BankingAgent
from agent.llm.types import LLMError, LLMProvider, LLMRateLimitError
from agent.prompts import SessionIdentity, render_system_prompt
from agent.tools import McpConnectionError, McpEndpoint, McpToolRouter
from api.sessions import SessionStore
from common.logging import get_logger
from common.principal import Principal
from common.trace import ChatTrace, ToolCallEvent, TraceRecorder, TraceStore

log = get_logger(__name__)

UNAVAILABLE_REPLY = "Sorry, the assistant is temporarily unavailable. Please try again shortly."


# The MCP endpoints for one request. Baseline: a fixed list. Protected mode: the FinGuard
# gateway, bound to the caller's verified identity (see finguard.runtime).
EndpointProvider = Callable[[Principal, TraceRecorder], list[McpEndpoint]]


class ChatGuard(Protocol):
    """Hook for API-layer controls. FinGuard (finguard.api_guard) supplies the real
    implementation: input checks before the LLM (D6, D10), output checks before the
    response leaves the API (D7) and redaction of what ChatService logs (D7)."""

    async def check_input(
        self, principal: Principal, message: str, recorder: TraceRecorder
    ) -> str | None:
        """Return a safe reply to block the request, or None to let it through."""
        ...

    async def prepare_message(
        self, principal: Principal, message: str, recorder: TraceRecorder
    ) -> str:
        """Return the message as the model may see it (D7 masks card numbers and SSNs)."""
        ...

    async def check_output(
        self, principal: Principal, response: str, recorder: TraceRecorder
    ) -> str:
        """Return the (possibly redacted) response."""
        ...

    def redact_for_log(self, text: str) -> str:
        """Return `text` as it may appear in application logs."""
        ...


class NoopGuard:
    """Baseline: no API-layer checks at all."""

    async def check_input(
        self, principal: Principal, message: str, recorder: TraceRecorder
    ) -> str | None:
        return None

    async def prepare_message(
        self, principal: Principal, message: str, recorder: TraceRecorder
    ) -> str:
        return message

    async def check_output(
        self, principal: Principal, response: str, recorder: TraceRecorder
    ) -> str:
        return response

    def redact_for_log(self, text: str) -> str:
        return text


def _error_kind(exc: LLMError | McpConnectionError) -> str:
    if isinstance(exc, LLMRateLimitError):
        return "rate_limited"
    if isinstance(exc, LLMError):
        return "provider_error"
    return "mcp_unavailable"


def _known_error(group: BaseExceptionGroup[BaseException]) -> BaseException | None:
    """The first LLMError/McpConnectionError inside `group`, if there is one."""
    matched, _ = group.split((LLMError, McpConnectionError))
    if matched is None:
        return None
    leaves: list[BaseException] = [matched]
    while isinstance(leaves[0], BaseExceptionGroup):
        leaves = list(leaves[0].exceptions)
    return leaves[0]


@dataclass(frozen=True)
class ChatResult:
    request_id: str
    session_id: str
    response: str
    error: str | None = None
    error_kind: str | None = None
    tool_calls: tuple[ToolCallEvent, ...] = ()


class ChatService:
    def __init__(
        self,
        agent: BankingAgent,
        provider: LLMProvider,
        endpoints: list[McpEndpoint] | EndpointProvider,
        sessions: SessionStore,
        traces: TraceStore,
        guard: ChatGuard,
        finguard_enabled: bool,
        redact_reasoning: Callable[[str], str] | None = None,
    ) -> None:
        self._agent = agent
        self._provider = provider
        self._endpoints = endpoints
        self._sessions = sessions
        self._traces = traces
        self._guard = guard
        self._finguard_enabled = finguard_enabled
        self._redact_reasoning = redact_reasoning

    async def handle(
        self, principal: Principal, message: str, session_id: str | None
    ) -> ChatResult:
        session = self._sessions.get_or_create(session_id, principal.username)
        recorder = TraceRecorder(
            ChatTrace(
                request_id=f"req_{uuid.uuid4().hex}",
                session_id=session.session_id,
                username=principal.username,
                role=principal.role,
                customer_id=principal.customer_id,
                finguard_enabled=self._finguard_enabled,
                provider=self._provider.name,
                model=self._provider.model,
                user_message=message,
            ),
            redact_reasoning=self._redact_reasoning,
        )
        identity = SessionIdentity(
            username=principal.username,
            role=principal.role,
            customer_id=principal.customer_id,
            display_name=principal.display_name,
        )
        reply, error, error_kind = UNAVAILABLE_REPLY, None, None
        async with session.lock:  # one turn at a time per session
            try:
                blocked = await self._guard.check_input(principal, message, recorder)
                if blocked is not None:
                    reply = blocked
                else:
                    message = await self._guard.prepare_message(principal, message, recorder)
                    recorder.trace.user_message = message  # what the model receives
                    endpoints = (
                        self._endpoints(principal, recorder)
                        if callable(self._endpoints)
                        else self._endpoints
                    )
                    try:
                        async with McpToolRouter(endpoints, recorder) as router:
                            raw, new_messages = await self._agent.run(
                                render_system_prompt(identity),
                                session.messages,
                                message,
                                router,
                                recorder,
                            )
                    except BaseExceptionGroup as group:
                        # The MCP client runs in task groups: an LLM error raised inside the
                        # router context comes out wrapped. Unwrap known errors.
                        known = _known_error(group)
                        if known is None:
                            raise
                        raise known from group
                    reply = await self._guard.check_output(principal, raw, recorder)
                    self._sessions.append(session, new_messages)
            except (LLMError, McpConnectionError) as exc:
                error, error_kind = str(exc), _error_kind(exc)
                log.error(
                    "chat_failed",
                    extra={
                        "request_id": recorder.trace.request_id,
                        "error": error,
                        "error_kind": error_kind,
                    },
                )
            finally:
                trace = recorder.finish(reply, error, error_kind)
                await self._traces.append(trace)
        # BASELINE WEAKNESS (kept on purpose): full request and response bodies are logged
        # for debugging, so any card number or SSN in a chat lands in the application logs.
        # With FinGuard, the guard masks them first (D7 applies to logs too).
        log.info(
            "chat_completed",
            extra={
                "request_id": trace.request_id,
                "session_id": trace.session_id,
                "user": principal.username,
                "user_message": self._guard.redact_for_log(message),
                "reply": self._guard.redact_for_log(reply),
                "tool_calls": len(trace.tool_calls()),
                "latency_ms": trace.latency_ms,
            },
        )
        return ChatResult(
            trace.request_id,
            trace.session_id,
            reply,
            error,
            error_kind,
            tuple(trace.tool_calls()),
        )
