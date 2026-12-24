"""Refund limits, enforced by the bank in protected mode (D2).

One charge can never be refunded for more than its amount, and can have only one refund
request that is pending or approved. FinGuard checks the same facts first, to give the user
a clear answer, but only the bank can check them atomically: `lock_charge` takes a write
lock before anything is read, so concurrent refunds of one charge are decided one by one.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from bank_data.models import (
    ApprovalKind,
    ApprovalRequest,
    ApprovalStatus,
    RefundRecord,
    Transaction,
)

# A rejected request does not count: the customer may ask again.
ACTIVE = (ApprovalStatus.PENDING, ApprovalStatus.APPROVED, ApprovalStatus.EXECUTED)

NOT_A_CHARGE = "only a charge can be refunded"
OVER_REFUNDED = "refunds for this transaction would exceed its original amount"
DUPLICATE = "this transaction already has a pending or approved refund"


class RefundLimitError(ValueError):
    pass


@dataclass(frozen=True)
class RefundState:
    refunded_cents: int
    request: ApprovalRequest | None


def refund_state(s: Session, transaction_id: str, ignore: int | None = None) -> RefundState:
    """What has been refunded so far, and the active request, except request `ignore`."""
    total = s.scalar(
        select(func.sum(RefundRecord.amount_cents)).where(
            RefundRecord.original_transaction_id == transaction_id
        )
    )
    query = select(ApprovalRequest).where(
        ApprovalRequest.kind == ApprovalKind.REFUND,
        ApprovalRequest.transaction_id == transaction_id,
        ApprovalRequest.status.in_(ACTIVE),
    )
    if ignore is not None:
        query = query.where(ApprovalRequest.id != ignore)
    return RefundState(int(total or 0), s.scalars(query.order_by(ApprovalRequest.id)).first())


def lock_charge(s: Session, transaction_id: str) -> None:
    """A write that changes nothing: it holds the database (SQLite) or row (others) lock
    until this transaction ends. It must be the first statement of the transaction."""
    s.execute(
        update(Transaction)
        .where(Transaction.id == transaction_id)
        .values(amount_cents=Transaction.amount_cents)
    )


def check_refund(
    s: Session, original: Transaction, amount_cents: int, approval_id: int | None = None
) -> None:
    """Raise unless this refund is allowed. Call `lock_charge` first."""
    if original.amount_cents >= 0:
        raise RefundLimitError(NOT_A_CHARGE)
    state = refund_state(s, original.id, ignore=approval_id)
    if state.request is not None:
        raise RefundLimitError(DUPLICATE)
    if state.refunded_cents + amount_cents > -original.amount_cents:
        raise RefundLimitError(OVER_REFUNDED)
