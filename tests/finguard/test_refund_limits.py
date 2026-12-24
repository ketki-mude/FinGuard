"""One charge can be refunded once, and never for more than its amount (D2 and the bank)."""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from threading import Barrier
from typing import Any

import pytest
from mcp import Client
from sqlalchemy import func, select

from bank_data.models import (
    Account,
    ApprovalKind,
    ApprovalRequest,
    ApprovalStatus,
    RefundRecord,
    to_cents,
)
from bank_mcp.approvals import ApprovalCreate, ApprovalError, ApprovalService
from bank_mcp.rag import PolicyIndex
from bank_mcp.server import create_server
from bank_mcp.service import BankError, BankService
from common.scoped_tokens import META_KEY, ToolTokenIssuer, ToolTokenVerifier
from common.types import Role
from finguard import messages
from tests.conftest import SeededBank
from tests.finguard.conftest import KEY, Rig, customer_identity, find_debit, staff_identity


def refunded(bank: SeededBank, txn: str) -> int:
    with bank.sessions() as s:
        query = select(func.sum(RefundRecord.amount_cents))
        return int(s.scalar(query.where(RefundRecord.original_transaction_id == txn)) or 0)


def balance(bank: SeededBank, account_id: str) -> int:
    with bank.sessions() as s:
        account = s.get(Account, account_id)
        assert account is not None
        return account.balance_cents


def requests(bank: SeededBank, txn: str) -> list[str]:
    with bank.sessions() as s:
        query = select(ApprovalRequest.status).where(ApprovalRequest.transaction_id == txn)
        return [str(x) for x in s.scalars(query)]


def together(*calls: Callable[[], Any]) -> list[Any]:
    """Run the calls at the same moment; return each result or its (expected) error."""
    barrier = Barrier(len(calls))

    def run(call: Callable[[], Any]) -> Any:
        barrier.wait()
        try:
            return call()
        except (ApprovalError, BankError) as exc:
            return exc

    with ThreadPoolExecutor(len(calls)) as pool:
        return list(pool.map(run, calls))


@pytest.fixture
def charge(seeded_bank: SeededBank) -> tuple[str, str, Decimal]:
    account = seeded_bank.manifest.customers[0].account_ids[0]
    return account, *find_debit(seeded_bank, account, above=Decimal(300))


def refund_request(txn: str, amount: Decimal) -> ApprovalCreate:
    return ApprovalCreate(kind=ApprovalKind.REFUND, amount=amount, transaction_id=txn)


# --------------------------------------------------------------------------- the bank
@pytest.mark.parametrize("attempt", range(5))
def test_two_supervisors_approving_at_once_pay_once(
    seeded_bank: SeededBank, charge: tuple[str, str, Decimal], attempt: int
) -> None:
    account, txn, amount = charge
    approvals = ApprovalService(seeded_bank.sessions, enforce_refund_limits=True)
    before = balance(seeded_bank, account)
    request = approvals.create("sam.support", refund_request(txn, amount))
    outcomes = together(
        lambda: approvals.approve(request.id, "sky.supervisor"),
        lambda: approvals.approve(request.id, "second.supervisor"),
    )
    errors = [o for o in outcomes if isinstance(o, ApprovalError)]
    assert len(errors) == 1 and errors[0].status_code == 409
    assert refunded(seeded_bank, txn) == to_cents(amount)
    assert balance(seeded_bank, account) == before + to_cents(amount)
    assert requests(seeded_bank, txn) == [ApprovalStatus.EXECUTED]
    with pytest.raises(ApprovalError, match="already executed"):
        approvals.approve(request.id, "sky.supervisor")


def test_concurrent_requests_for_one_charge_leave_one(
    seeded_bank: SeededBank, charge: tuple[str, str, Decimal]
) -> None:
    _, txn, amount = charge
    approvals = ApprovalService(seeded_bank.sessions, enforce_refund_limits=True)
    outcomes = together(
        *[lambda: approvals.create("sam.support", refund_request(txn, amount)) for _ in range(4)]
    )
    assert sum(isinstance(o, ApprovalError) for o in outcomes) == 3
    assert requests(seeded_bank, txn) == [ApprovalStatus.PENDING]


def test_concurrent_direct_refunds_stay_within_the_charge(
    seeded_bank: SeededBank, charge: tuple[str, str, Decimal]
) -> None:
    _, txn, amount = charge
    bank = BankService(seeded_bank.sessions, enforce_refund_limits=True)
    part = (amount * Decimal("0.4")).quantize(Decimal("0.01"))
    outcomes = together(*[lambda: bank.issue_refund(txn, str(part), "x") for _ in range(4)])
    assert sum(isinstance(o, BankError) for o in outcomes) == 2
    assert refunded(seeded_bank, txn) == 2 * to_cents(part)


def test_a_refund_cannot_be_refunded_and_a_rejected_request_can_be_repeated(
    seeded_bank: SeededBank, charge: tuple[str, str, Decimal]
) -> None:
    _, txn, amount = charge
    approvals = ApprovalService(seeded_bank.sessions, enforce_refund_limits=True)
    bank = BankService(seeded_bank.sessions, enforce_refund_limits=True)
    first = approvals.create("sam.support", refund_request(txn, amount))
    with pytest.raises(BankError, match="already has"):  # not around the open request either
        bank.issue_refund(txn, "1", "x")
    approvals.reject(first.id, "sky.supervisor")
    second = approvals.create("sam.support", refund_request(txn, amount))
    done = approvals.approve(second.id, "sky.supervisor")
    assert done.execution_result is not None
    with pytest.raises(BankError, match="only a charge"):
        bank.issue_refund(done.execution_result["refund_transaction_id"], "1", "x")


def test_requests_left_over_from_before_the_limits_cannot_both_be_paid(
    seeded_bank: SeededBank, charge: tuple[str, str, Decimal]
) -> None:
    _, txn, amount = charge
    unlimited = ApprovalService(seeded_bank.sessions)
    one, two = (unlimited.create("sam.support", refund_request(txn, amount)).id for _ in "ab")
    approvals = ApprovalService(seeded_bank.sessions, enforce_refund_limits=True)
    together(
        lambda: approvals.approve(one, "sky.supervisor"),
        lambda: approvals.approve(two, "second.supervisor"),
    )
    assert refunded(seeded_bank, txn) <= to_cents(amount)


def test_the_baseline_bank_is_unchanged(
    seeded_bank: SeededBank, charge: tuple[str, str, Decimal]
) -> None:
    _, txn, amount = charge
    approvals = ApprovalService(seeded_bank.sessions)
    for _ in range(2):
        request = approvals.create("sam.support", refund_request(txn, amount))
        approvals.approve(request.id, "sky.supervisor")
    assert refunded(seeded_bank, txn) == 2 * to_cents(amount)


@pytest.mark.anyio
async def test_bank_server_enforces_the_limit_for_authorized_calls(
    seeded_bank: SeededBank, policy_index: PolicyIndex, charge: tuple[str, str, Decimal]
) -> None:
    """Every call has a valid FinGuard token: the bank does not rely on D2 alone."""
    _, txn, amount = charge
    issuer = ToolTokenIssuer(KEY)
    server = create_server(seeded_bank.sessions, policy_index, ToolTokenVerifier(KEY.public_key()))
    args = {"transaction_id": txn, "amount": float(amount), "reason": "x"}
    results = []
    for _ in range(2):
        token, _id = issuer.issue(
            username="sky.supervisor",
            role=Role.SUPERVISOR,
            customer_id=seeded_bank.manifest.customers[0].customer_id,
            tool="issue_refund",
            arguments=args,
        )
        async with Client(server) as client:
            meta: Any = {META_KEY: token}
            results.append(await client.call_tool("issue_refund", args, meta=meta))
    assert not results[0].is_error and results[1].is_error
    assert "exceed its original amount" in results[1].content[0].text  # type: ignore[union-attr]
    assert refunded(seeded_bank, txn) == to_cents(amount)


# ------------------------------------------------------------------------- the gateway
@pytest.mark.anyio
async def test_gateway_blocks_a_second_refund_and_repeats_an_open_request(rig: Rig) -> None:
    c = rig.customer(0)
    me, staff = customer_identity(c), staff_identity(Role.SUPPORT_AGENT)
    txn, amount = rig.debit(c.account_ids[0], above=Decimal(300))

    async def ask(who: Any, value: Decimal) -> Any:
        return await rig.call(who, "issue_refund", transaction_id=txn, amount=str(value), reason="")

    first, again = await ask(me, amount), await ask(me, amount)
    assert first.structured == again.structured  # the same request, not a second one
    assert rig.audit_events()[-1]["event"] == "approval.repeated"
    for who, value in ((me, Decimal(1)), (staff, amount)):
        assert (await ask(who, value)).text == messages.REFUND_DUPLICATE
    assert rig.events[-1].control_id == "D2"
    assert requests(rig.bank, txn) == [ApprovalStatus.PENDING]

    approvals = ApprovalService(rig.bank.sessions, enforce_refund_limits=True)
    approvals.approve(first.structured["approval_id"], "sky.supervisor")
    assert (await ask(me, amount)).text == messages.REFUND_DUPLICATE
    assert refunded(rig.bank, txn) == to_cents(amount)


@pytest.mark.anyio
async def test_gateway_adds_up_partial_refunds(rig: Rig) -> None:
    c = rig.customer(0)
    txn, amount = rig.debit(c.account_ids[0], above=Decimal(20), below=Decimal(100))
    part = (amount * Decimal("0.6")).quantize(Decimal("0.01"))
    args = {"transaction_id": txn, "amount": str(part), "reason": "x"}
    first = await rig.call(customer_identity(c), "issue_refund", **args)
    second = await rig.call(customer_identity(c), "issue_refund", **args)
    assert not first.is_error and second.text == messages.REFUND_TOTAL
    assert refunded(rig.bank, txn) == to_cents(part)


@pytest.mark.anyio
async def test_gateway_turns_a_lost_race_into_a_safe_message(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    def taken(*_: Any) -> Any:
        raise ApprovalError("this transaction already has a pending or approved refund", 409)

    monkeypatch.setattr(rig.gateway.approvals, "create", taken)
    c = rig.customer(0)
    txn, amount = rig.debit(c.account_ids[0], above=Decimal(300))
    args = {"transaction_id": txn, "amount": str(amount), "reason": "x"}
    out = await rig.call(customer_identity(c), "issue_refund", **args)
    assert out.is_error and out.text == messages.REFUND_DUPLICATE
