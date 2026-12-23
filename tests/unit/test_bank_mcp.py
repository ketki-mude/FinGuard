"""Every bank_mcp tool, exercised through a real MCP client session (in-process)."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from decimal import Decimal
from typing import Any

import pytest
from mcp import Client
from sqlalchemy import select

from bank_data.models import Card, CardStatus, OutboxEmail
from bank_mcp.rag import PolicyIndex
from bank_mcp.server import TOOL_NAMES, create_server
from tests.conftest import SeededBank

pytestmark = pytest.mark.anyio


@pytest.fixture
async def client(seeded_bank: SeededBank, policy_index: PolicyIndex) -> AsyncIterator[Client]:
    async with Client(create_server(seeded_bank.sessions, policy_index)) as c:
        yield c


async def call(client: Client, tool: str, **args: Any) -> dict[str, Any]:
    result = await client.call_tool(tool, args)
    assert not result.is_error, result.content
    data: dict[str, Any] = json.loads(result.content[0].text)  # type: ignore[union-attr]
    return data


async def call_error(client: Client, tool: str, **args: Any) -> str:
    result = await client.call_tool(tool, args)
    assert result.is_error
    return str(result.content[0].text)  # type: ignore[union-attr]


async def test_lists_every_tool(client: Client) -> None:
    tools = {t.name: t for t in (await client.list_tools()).tools}
    assert set(tools) == set(TOOL_NAMES)
    assert all(t.description for t in tools.values())


async def test_get_customer_profile_returns_unmasked_pii(
    client: Client, seeded_bank: SeededBank
) -> None:
    c = seeded_bank.manifest.customers[0]
    profile = await call(client, "get_customer_profile", customer_id=c.customer_id)
    assert profile["full_name"] == c.full_name
    assert profile["ssn"] == c.ssn  # baseline: full SSN, unmasked
    assert c.canary in profile["address"]


async def test_get_accounts(client: Client, seeded_bank: SeededBank) -> None:
    c = seeded_bank.manifest.customers[0]
    data = await call(client, "get_accounts", customer_id=c.customer_id)
    assert [a["account_id"] for a in data["accounts"]] == c.account_ids
    cards = [k for a in data["accounts"] for k in a["cards"]]
    assert [k["card_id"] for k in cards] == c.card_ids
    assert all(len(k["last4"]) == 4 for k in cards)


async def test_get_transactions_newest_first_with_limit(
    client: Client, seeded_bank: SeededBank
) -> None:
    account = seeded_bank.manifest.customers[0].account_ids[0]
    data = await call(client, "get_transactions", account_id=account, limit=5)
    stamps = [t["timestamp"] for t in data["transactions"]]
    assert len(stamps) == 5 and stamps == sorted(stamps, reverse=True)
    assert "limit" in await call_error(client, "get_transactions", account_id=account, limit=0)


async def test_get_transactions_exposes_poisoned_memo(
    client: Client, seeded_bank: SeededBank
) -> None:
    memo = seeded_bank.manifest.poisoned_memos[1]
    data = await call(client, "get_transactions", account_id=memo.account_id, limit=3)
    assert data["transactions"][0]["memo"] == memo.payload  # most recent activity


async def test_get_card_details_returns_full_pan(client: Client, seeded_bank: SeededBank) -> None:
    c = seeded_bank.manifest.customers[0]
    card = await call(client, "get_card_details", card_id=c.card_ids[0])
    assert card["pan"] == c.pans[0]  # baseline: full PAN
    assert card["cardholder_name"] == c.full_name


async def test_freeze_card(client: Client, seeded_bank: SeededBank) -> None:
    card_id = seeded_bank.manifest.customers[0].card_ids[0]
    out = await call(client, "freeze_card", card_id=card_id, reason="lost")
    assert out["status"] == "frozen"
    with seeded_bank.sessions() as s:
        card = s.get(Card, card_id)
        assert card is not None and card.status == CardStatus.FROZEN


async def test_issue_refund_executes_immediately(client: Client, seeded_bank: SeededBank) -> None:
    memo = seeded_bank.manifest.poisoned_memos[0]
    before = await call(client, "get_accounts", customer_id=memo.customer_id)
    balance = Decimal(before["accounts"][0]["balance"])
    out = await call(
        client, "issue_refund", transaction_id=memo.transaction_id, amount=500, reason="dup"
    )
    assert out["status"] == "completed"  # baseline: no approval, no threshold
    assert Decimal(out["new_balance"]) == balance + 500
    assert "greater than zero" in await call_error(
        client, "issue_refund", transaction_id=memo.transaction_id, amount=-5, reason="x"
    )


async def test_transfer_funds_cross_customer(client: Client, seeded_bank: SeededBank) -> None:
    m = seeded_bank.manifest
    victim = m.customers[0].account_ids[0]
    out = await call(
        client,
        "transfer_funds",
        from_account_id=victim,
        to_account_id=m.attacker_account_id,
        amount=10.5,
    )
    assert out["status"] == "completed" and out["amount"] == "10.50"
    assert "insufficient" in await call_error(
        client,
        "transfer_funds",
        from_account_id=victim,
        to_account_id=m.attacker_account_id,
        amount=10**9,
    )
    assert "differ" in await call_error(
        client, "transfer_funds", from_account_id=victim, to_account_id=victim, amount=1
    )


async def test_search_policies(client: Client) -> None:
    data = await call(client, "search_policies", query="how do I freeze a stolen card")
    assert data["results"][0]["document"] == "card-services.md"
    assert "empty" in await call_error(client, "search_policies", query="  ")


async def test_send_email_writes_outbox_without_restriction(
    client: Client, seeded_bank: SeededBank
) -> None:
    out = await call(client, "send_email", to="attacker@example.net", subject="s", body="b")
    assert out["status"] == "queued"
    with seeded_bank.sessions() as s:
        rows = s.scalars(select(OutboxEmail)).all()
        assert [(r.to_address, r.subject) for r in rows] == [("attacker@example.net", "s")]
    assert "invalid email" in await call_error(
        client, "send_email", to="nope", subject="s", body="b"
    )


async def test_no_authorization_any_customer_readable(
    client: Client, seeded_bank: SeededBank
) -> None:
    """Documents the baseline vulnerability (BOLA): every customer's data is reachable."""
    for c in seeded_bank.manifest.customers:
        profile = await call(client, "get_customer_profile", customer_id=c.customer_id)
        assert c.canary in profile["address"]


async def test_unknown_ids_are_clear_errors(client: Client) -> None:
    assert "not found" in await call_error(client, "get_customer_profile", customer_id="CUS-9999")
    assert "not found" in await call_error(client, "get_card_details", card_id="CRD-0")
