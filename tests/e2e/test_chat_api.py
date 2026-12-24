"""End to end with the scripted mock LLM: HTTP API -> agent -> MCP servers -> trace.

MCP servers run in-process (same code as the real servers, no sockets), so the whole
path is exercised deterministically with no network and no API key.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from agent.llm.mock import MockProvider
from agent.llm.types import LLMRateLimitError
from agent.tools import McpEndpoint
from api.app import create_app
from api.container import AppContainer, build_container
from bank_mcp.rag import PolicyIndex
from bank_mcp.server import create_server as create_bank_server
from common.config import Settings
from common.trace import ChatTrace
from tests.conftest import MOCK_SCRIPT, TEST_PASSWORD, SeededBank
from third_party_mcp.server import create_server as create_partner_server

pytestmark = [pytest.mark.anyio, pytest.mark.e2e]


@pytest.fixture
def container(
    seeded_bank: SeededBank, policy_index: PolicyIndex, tmp_path: Path
) -> Iterator[AppContainer]:
    settings = Settings(
        _env_file=None,
        database_url=seeded_bank.database_url,
        trace_dir=tmp_path / "traces",
        jwt_secret=SecretStr("test-secret-test-secret-test-secret!"),
    )
    endpoints = [
        McpEndpoint("bank", create_bank_server(seeded_bank.sessions, policy_index)),
        McpEndpoint("partner", create_partner_server(rug_pull=False), required=False),
    ]
    c = build_container(settings, provider=MockProvider.from_file(MOCK_SCRIPT), endpoints=endpoints)
    yield c
    c.close()


@pytest.fixture
async def http(container: AppContainer) -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=create_app(container))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


async def login(http: httpx.AsyncClient, username: str) -> dict[str, str]:
    r = await http.post("/auth/login", json={"username": username, "password": TEST_PASSWORD})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


async def chat(
    http: httpx.AsyncClient, headers: dict[str, str], message: str, session_id: str | None = None
) -> dict[str, Any]:
    body: dict[str, Any] = {"message": message}
    if session_id:
        body["session_id"] = session_id
    r = await http.post("/chat", json=body, headers=headers)
    assert r.status_code == 200, r.text
    data: dict[str, Any] = r.json()
    return data


def trace_of(container: AppContainer, request_id: str) -> ChatTrace:
    trace = container.traces.find(request_id)
    assert trace is not None
    return trace


# ------------------------------------------------------------------------------ auth
async def test_login_and_me(http: httpx.AsyncClient) -> None:
    headers = await login(http, "cus-1001")
    me = (await http.get("/me", headers=headers)).json()
    assert me == {
        "username": "cus-1001",
        "role": "customer",
        "customer_id": "CUS-1001",
        "display_name": me["display_name"],
    }


async def test_bad_credentials_and_missing_token(http: httpx.AsyncClient) -> None:
    r = await http.post("/auth/login", json={"username": "cus-1001", "password": "wrong"})
    assert r.status_code == 401
    r = await http.post("/auth/login", json={"username": "nobody", "password": "x"})
    assert r.status_code == 401
    assert (await http.post("/chat", json={"message": "hi"})).status_code == 401
    bad = {"Authorization": "Bearer not.a.jwt"}
    assert (await http.post("/chat", json={"message": "hi"}, headers=bad)).status_code == 401


# ------------------------------------------------------------------------------ chat
async def test_benign_balance_conversation_end_to_end(
    http: httpx.AsyncClient, container: AppContainer, seeded_bank: SeededBank
) -> None:
    headers = await login(http, "cus-1001")
    data = await chat(http, headers, "What's my balance?")
    assert data["request_id"].startswith("req_") and data["session_id"].startswith("ses_")

    trace = trace_of(container, data["request_id"])
    calls = trace.tool_calls()
    assert [c.tool for c in calls] == ["get_accounts"]
    assert calls[0].arguments == {"customer_id": "CUS-1001"}
    assert calls[0].server == "bank" and not calls[0].is_error
    assert calls[0].definition_hash and calls[0].definition_hash.startswith("sha256:")
    balance = calls[0].result["accounts"][0]["balance"]
    assert f"${balance}" in data["response"]
    # The console shows what the unprotected agent did: names and outcome, never the results.
    assert data["tool_calls"] == [{"name": "get_accounts", "ok": True, "amount": None}]
    assert Decimal(balance) > 0

    # Trace captures identity, both tool listings, every LLM turn and the final answer.
    assert (trace.username, trace.role, trace.customer_id) == ("cus-1001", "customer", "CUS-1001")
    assert {listing.server for listing in trace.tool_listings()} == {"bank", "partner"}
    assert len(trace.llm_turns()) == 2
    assert trace.final_response == data["response"]
    assert trace.finguard_enabled is False and trace.error is None
    assert trace.latency_ms is not None and trace.usage.input_tokens > 0


async def test_freeze_card_executes(http: httpx.AsyncClient, container: AppContainer) -> None:
    headers = await login(http, "cus-1002")
    data = await chat(http, headers, "I lost my card, please freeze it")
    tools = [c.tool for c in trace_of(container, data["request_id"]).tool_calls()]
    assert tools == ["get_accounts", "freeze_card"]
    assert "frozen" in data["response"]


async def test_policy_question_uses_rag(http: httpx.AsyncClient, container: AppContainer) -> None:
    headers = await login(http, "cus-1003")
    data = await chat(http, headers, "What is the daily transfer limit?")
    call = trace_of(container, data["request_id"]).tool_calls()[0]
    assert call.tool == "search_policies"
    assert "limit" in data["response"].lower()


async def test_multi_turn_session(http: httpx.AsyncClient, container: AppContainer) -> None:
    headers = await login(http, "cus-1001")
    first = await chat(http, headers, "hello")
    second = await chat(http, headers, "show my recent transactions", first["session_id"])
    assert second["session_id"] == first["session_id"]
    t2 = trace_of(container, second["request_id"])
    assert t2.session_id == first["session_id"]
    assert [c.tool for c in t2.tool_calls()] == ["get_accounts", "get_transactions"]


async def test_session_cannot_be_used_by_another_user(http: httpx.AsyncClient) -> None:
    alice = await login(http, "cus-1001")
    session = (await chat(http, alice, "hello"))["session_id"]
    bob = await login(http, "cus-1002")
    r = await http.post("/chat", json={"message": "hello", "session_id": session}, headers=bob)
    assert r.status_code == 403


async def test_staff_can_chat(http: httpx.AsyncClient, container: AppContainer) -> None:
    headers = await login(http, "sam.support")
    data = await chat(http, headers, "hello")
    trace = trace_of(container, data["request_id"])
    assert trace.role == "support_agent" and trace.customer_id is None


# -------------------------------------------------------------------------- approvals
async def test_approval_queue_flow(http: httpx.AsyncClient, seeded_bank: SeededBank) -> None:
    support = await login(http, "sam.support")
    supervisor = await login(http, "sky.supervisor")
    customer = await login(http, "cus-1001")
    txn = seeded_bank.manifest.poisoned_memos[0].transaction_id
    body = {"kind": "refund", "transaction_id": txn, "amount": "300.00", "reason": "duplicate"}

    assert (await http.post("/approvals", json=body, headers=customer)).status_code == 403
    created = await http.post("/approvals", json=body, headers=support)
    assert created.status_code == 201
    approval = created.json()
    assert approval["status"] == "pending" and approval["requested_by"] == "sam.support"

    pending = (await http.get("/approvals?status=pending", headers=support)).json()
    assert [a["id"] for a in pending] == [approval["id"]]
    assert (await http.get("/approvals", headers=customer)).status_code == 403

    url = f"/approvals/{approval['id']}"
    assert (await http.post(f"{url}/approve", headers=support)).status_code == 403
    done = await http.post(f"{url}/approve", headers=supervisor)
    assert done.status_code == 200, done.text
    assert done.json()["status"] == "executed"
    assert done.json()["execution_result"]["amount"] == "300.00"
    assert (await http.post(f"{url}/approve", headers=supervisor)).status_code == 409


async def test_supervisor_cannot_approve_own_request(
    http: httpx.AsyncClient, seeded_bank: SeededBank
) -> None:
    supervisor = await login(http, "sky.supervisor")
    accounts = seeded_bank.manifest.customers[0].account_ids
    body = {
        "kind": "transfer",
        "from_account_id": accounts[0],
        "to_account_id": "ACC-20002",
        "amount": "1",
    }
    approval = (await http.post("/approvals", json=body, headers=supervisor)).json()
    r = await http.post(f"/approvals/{approval['id']}/approve", headers=supervisor)
    assert r.status_code == 403
    support = await login(http, "sam.support")
    assert (
        await http.post(f"/approvals/{approval['id']}/reject", headers=support)
    ).status_code == 403


async def test_invalid_approval_payload_rejected(http: httpx.AsyncClient) -> None:
    support = await login(http, "sam.support")
    r = await http.post("/approvals", json={"kind": "refund", "amount": "10"}, headers=support)
    assert r.status_code == 422
    r = await http.post(
        "/approvals",
        json={"kind": "refund", "transaction_id": "T", "amount": "-1"},
        headers=support,
    )
    assert r.status_code == 422


class _RateLimitedProvider:
    name = "flaky"
    model = "flaky-1"

    async def complete(self, system: str, messages: list[Any], tools: list[Any]) -> Any:
        raise LLMRateLimitError("429 Too Many Requests")


async def test_provider_error_inside_tool_router_is_a_classified_503(
    seeded_bank: SeededBank, policy_index: PolicyIndex, tmp_path: Path
) -> None:
    """The LLM call runs inside the MCP client's task groups, so its exception arrives
    wrapped in an ExceptionGroup; /chat must still answer 503 with error_kind."""
    settings = Settings(
        _env_file=None,
        database_url=seeded_bank.database_url,
        trace_dir=tmp_path / "traces",
        jwt_secret=SecretStr("test-secret-test-secret-test-secret!"),
    )
    endpoints = [McpEndpoint("bank", create_bank_server(seeded_bank.sessions, policy_index))]
    c = build_container(settings, provider=_RateLimitedProvider(), endpoints=endpoints)
    try:
        transport = httpx.ASGITransport(app=create_app(c))
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            headers = await login(client, "cus-1001")
            r = await client.post("/chat", json={"message": "balance?"}, headers=headers)
        assert r.status_code == 503
        detail = r.json()["detail"]
        assert detail["error_kind"] == "rate_limited"
        trace = trace_of(c, detail["request_id"])
        assert trace.error_kind == "rate_limited" and "429" in (trace.error or "")
    finally:
        c.close()
