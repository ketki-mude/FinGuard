"""Dependency wiring for the API. Tests build it with injected fakes."""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import Engine

from agent.graph import BankingAgent
from agent.llm import LLMProvider, create_provider
from agent.tools import McpEndpoint, resolve_endpoints
from api.approvals import ApprovalService
from api.chat import ChatGuard, ChatService, EndpointProvider, NoopGuard
from api.security import TokenService, UserStore
from api.sessions import SessionStore
from bank_data.db import create_schema, make_engine, make_session_factory
from common.config import Settings
from common.trace import TraceStore
from finguard.audit import AuditLog
from finguard.dlp import ALL_MASK, Dlp
from finguard.runtime import FinGuard, gateway_tokens, http_endpoints


@dataclass
class AppContainer:
    settings: Settings
    engine: Engine
    users: UserStore
    tokens: TokenService
    chat: ChatService
    approvals: ApprovalService
    traces: TraceStore
    audit: AuditLog | None = None  # FinGuard's audit log (D9); None in baseline mode

    def close(self) -> None:
        self.engine.dispose()


def build_container(
    settings: Settings,
    *,
    provider: LLMProvider | None = None,
    endpoints: list[McpEndpoint] | EndpointProvider | None = None,
    guard: ChatGuard | None = None,
    finguard: FinGuard | None = None,
) -> AppContainer:
    """Wire the API. With FINGUARD_ENABLED=true the agent is unchanged: only its MCP
    endpoint (the FinGuard proxy) and the API-layer guard differ from baseline mode."""
    audit: AuditLog | None = None
    # Thinking text is masked in traces in BOTH modes: it is not evidence the oracles use,
    # and unlike tool results nobody decided to keep it raw.
    dlp = Dlp()

    def redact_reasoning(text: str) -> str:
        return finguard.guard.redact_for_log(text) if finguard else dlp.redact(text, ALL_MASK).text

    if settings.finguard_enabled:
        finguard = finguard or FinGuard.from_settings(settings)
        guard = guard or finguard.guard
        audit = finguard.audit
        if endpoints is None:
            endpoints = http_endpoints(settings.finguard_proxy_url, gateway_tokens(settings))
    engine = make_engine(settings.database_url)
    create_schema(engine)
    db = make_session_factory(engine)
    traces = TraceStore(settings.trace_dir)
    llm = provider or create_provider(settings)
    chat = ChatService(
        agent=BankingAgent(llm, max_steps=settings.agent_max_steps),
        provider=llm,
        endpoints=endpoints if endpoints is not None else resolve_endpoints(settings),
        sessions=SessionStore(settings.session_max_turns),
        traces=traces,
        guard=guard or NoopGuard(),
        finguard_enabled=settings.finguard_enabled,
        redact_reasoning=redact_reasoning,
    )
    return AppContainer(
        settings=settings,
        engine=engine,
        users=UserStore(db),
        tokens=TokenService.from_settings(settings),
        chat=chat,
        approvals=ApprovalService(db),
        traces=traces,
        audit=audit,
    )
