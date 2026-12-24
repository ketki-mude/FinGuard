"""Dependency wiring for the API. Tests build it with injected fakes."""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import Engine

from agent.graph import BankingAgent
from agent.llm import LLMProvider, create_provider
from agent.tools import McpEndpoint, resolve_endpoints
from api.backend import Backend, LocalBackend, RemoteBackend
from api.chat import ChatGuard, ChatService, EndpointProvider, NoopGuard
from api.sessions import SessionStore
from bank_data.auth import UserStore
from bank_data.db import create_schema, make_engine, make_session_factory
from bank_mcp.approvals import ApprovalService
from common.config import Settings
from common.keys import load_public_key
from common.trace import TraceStore
from common.user_tokens import TokenService
from finguard.api_guard import FinGuardChatGuard
from finguard.audit import AuditLog
from finguard.dlp import ALL_MASK, Dlp
from finguard.runtime import FinGuard, build_api_guard, http_endpoints


@dataclass
class AppContainer:
    settings: Settings
    tokens: TokenService
    chat: ChatService
    backend: Backend
    traces: TraceStore
    engine: Engine | None = None  # None in protected mode over HTTP: no database access
    audit: AuditLog | None = None  # the in-process FinGuard's audit log (D9), if any

    def close(self) -> None:
        if self.engine is not None:
            self.engine.dispose()


def build_container(
    settings: Settings,
    *,
    provider: LLMProvider | None = None,
    endpoints: list[McpEndpoint] | EndpointProvider | None = None,
    guard: ChatGuard | None = None,
    finguard: FinGuard | None = None,
) -> AppContainer:
    """Wire the API. The agent is the same in both modes: only its MCP endpoint and the
    API-layer guard differ.

    With FINGUARD_ENABLED=true and no `finguard`, FinGuard runs as its own service: the API
    forwards the user's token to it and never touches the database, a signing key or the
    audit file (D12). Passing `finguard` runs the gateway in this process instead (tests
    and the red-team harness)."""
    # Thinking text is masked in traces in BOTH modes: it is not evidence the oracles use,
    # and unlike tool results nobody decided to keep it raw.
    dlp = Dlp()

    def redact_reasoning(text: str) -> str:
        if isinstance(guard, FinGuardChatGuard):
            return guard.redact_for_log(text)
        return dlp.redact(text, ALL_MASK).text

    engine: Engine | None = None
    audit: AuditLog | None = None
    backend: Backend
    if settings.finguard_enabled and finguard is None:
        remote = RemoteBackend(settings.finguard_service_url)
        backend = remote
        tokens = TokenService.verifier(load_public_key(settings.finguard_public_key_path))
        guard = guard or build_api_guard(settings, remote)
        endpoints = endpoints or http_endpoints(settings.finguard_proxy_url)
    else:
        if settings.finguard_enabled and finguard is not None:
            guard = guard or finguard.guard
            audit = finguard.audit
        engine = make_engine(settings.database_url)
        create_schema(engine)
        db = make_session_factory(engine)
        tokens = TokenService.from_settings(settings)
        approvals = ApprovalService(db, enforce_refund_limits=settings.finguard_enabled)
        backend = LocalBackend(UserStore(db), tokens, approvals, audit)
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
        tokens=tokens,
        chat=chat,
        backend=backend,
        traces=traces,
        audit=audit,
    )
