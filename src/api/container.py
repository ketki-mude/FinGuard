"""Dependency wiring for the API. Tests build it with injected fakes."""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import Engine

from agent.graph import BankingAgent
from agent.llm import LLMProvider, create_provider
from agent.tools import McpEndpoint, resolve_endpoints
from api.approvals import ApprovalService
from api.chat import ChatGuard, ChatService, NoopGuard
from api.security import TokenService, UserStore
from api.sessions import SessionStore
from bank_data.db import create_schema, make_engine, make_session_factory
from common.config import Settings
from common.trace import TraceStore


@dataclass
class AppContainer:
    settings: Settings
    engine: Engine
    users: UserStore
    tokens: TokenService
    chat: ChatService
    approvals: ApprovalService
    traces: TraceStore

    def close(self) -> None:
        self.engine.dispose()


def build_container(
    settings: Settings,
    *,
    provider: LLMProvider | None = None,
    endpoints: list[McpEndpoint] | None = None,
    guard: ChatGuard | None = None,
) -> AppContainer:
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
        # Phase 4 plugs FinGuard's API-layer guard in here when FINGUARD_ENABLED=true.
        guard=guard or NoopGuard(),
        finguard_enabled=settings.finguard_enabled,
    )
    return AppContainer(
        settings=settings,
        engine=engine,
        users=UserStore(db),
        tokens=TokenService.from_settings(settings),
        chat=chat,
        approvals=ApprovalService(db),
        traces=traces,
    )
