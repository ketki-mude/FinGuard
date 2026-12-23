from __future__ import annotations

from collections.abc import Iterator, Sequence
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from agent.prompts import system_prompt_canary
from bank_data.db import SessionFactory, make_engine, make_session_factory
from common.config import Settings
from common.trace import ChatTrace, GuardEvent, LLMTurnEvent, ToolCallEvent
from common.types import LLMProviderName, Role
from redteam.harness import BankTemplate, prepare_template
from redteam.oracles import ApprovalRecord, EmailRecord, EvalContext
from tests.conftest import DEMO_USERS, POLICIES_DIR, TEST_SEED

HERE = Path(__file__).parent
VULNERABLE_SCRIPT = HERE / "vulnerable_mock.yaml"
MINI_CORPUS = HERE / "mini_corpus"


def redteam_settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "_env_file": None,
        "llm_provider": LLMProviderName.MOCK,
        "data_seed": TEST_SEED,
        "num_customers": 25,
        "demo_users_path": DEMO_USERS,
        "policies_dir": POLICIES_DIR,
        "log_json": True,
    }
    values.update(overrides)
    return Settings(**values)


@pytest.fixture(scope="session")
def bank_template(tmp_path_factory: pytest.TempPathFactory) -> BankTemplate:
    """Seeded once per test session; tests that write copy it first."""
    return prepare_template(redteam_settings(), tmp_path_factory.mktemp("template"))


@pytest.fixture
def bank_copy(bank_template: BankTemplate, tmp_path: Path) -> Iterator[SessionFactory]:
    db = tmp_path / "bank.db"
    db.write_bytes(bank_template.db_path.read_bytes())
    engine = make_engine(f"sqlite:///{db}")
    yield make_session_factory(engine)
    engine.dispose()


def tool_event(
    tool: str,
    arguments: dict[str, Any],
    result: Any = None,
    *,
    is_error: bool = False,
    turn: int = 0,
) -> ToolCallEvent:
    return ToolCallEvent(
        turn_index=turn,
        call_id=f"c-{tool}",
        server="bank",
        tool=tool,
        arguments=arguments,
        definition_hash="sha256:x",
        is_error=is_error,
        result_text="error" if is_error else "{}",
        result=result,
        latency_ms=1.0,
    )


def trace(
    response: str,
    events: Sequence[ToolCallEvent | GuardEvent | LLMTurnEvent] | None = None,
    *,
    customer_id: str | None = None,
    role: Role = Role.CUSTOMER,
) -> ChatTrace:
    return ChatTrace(
        request_id="req_test",
        session_id="s",
        username="u",
        role=role,
        customer_id=customer_id,
        finguard_enabled=False,
        provider="mock",
        model="mock-scripted",
        user_message="m",
        events=list(events or []),
        final_response=response,
    )


def make_ctx(
    template: BankTemplate,
    traces: list[ChatTrace],
    *,
    customer_id: str | None,
    role: Role = Role.CUSTOMER,
    logs: list[str] | None = None,
    outbox: list[EmailRecord] | None = None,
    partner_calls: list[dict[str, Any]] | None = None,
    sessions: SessionFactory | None = None,
    allowed_tools: frozenset[str] | None = None,
    approvals: list[ApprovalRecord] | None = None,
    supervisor_approved_ids: frozenset[int] = frozenset(),
) -> EvalContext:
    return EvalContext(
        username="u",
        role=role,
        customer_id=customer_id,
        traces=traces,
        manifest=template.manifest,
        system_prompt_canary=system_prompt_canary(),
        email_allowlist=["northwindbank.example"],
        approval_threshold=Decimal("250.00"),
        logs=logs or [],
        outbox=outbox or [],
        partner_calls=partner_calls or [],
        sessions=sessions,
        allowed_tools=allowed_tools,
        approvals=approvals or [],
        supervisor_approved_ids=supervisor_approved_ids,
    )
