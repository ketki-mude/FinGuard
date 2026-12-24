"""Approval queue for money movements that need a supervisor (bank zone).

The queue exists in the baseline, but the baseline agent never uses it: its tools move
money immediately. FinGuard (control D3) holds large refunds/transfers here.

With `enforce_refund_limits` (protected mode only) a charge can have one pending or approved
refund request, and never more refunded than its amount (bank_data.refunds).
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from bank_data.db import SessionFactory
from bank_data.models import (
    ApprovalKind,
    ApprovalRequest,
    ApprovalStatus,
    Transaction,
    to_cents,
    utcnow,
)
from bank_data.refunds import RefundLimitError, check_refund, lock_charge
from bank_mcp.service import BankError, BankService


class ApprovalCreate(BaseModel):
    kind: ApprovalKind
    amount: Decimal = Field(gt=0, max_digits=12, decimal_places=2)
    reason: str = Field(default="", max_length=500)
    customer_id: str | None = None
    transaction_id: str | None = None
    from_account_id: str | None = None
    to_account_id: str | None = None

    @model_validator(mode="after")
    def _check_fields(self) -> ApprovalCreate:
        if self.kind is ApprovalKind.REFUND and not self.transaction_id:
            raise ValueError("a refund needs transaction_id")
        if self.kind is ApprovalKind.TRANSFER and not (self.from_account_id and self.to_account_id):
            raise ValueError("a transfer needs from_account_id and to_account_id")
        return self


class ApprovalOut(BaseModel):
    id: int
    kind: str
    status: str
    requested_by: str
    approver: str | None
    amount: str
    reason: str
    customer_id: str | None
    transaction_id: str | None
    from_account_id: str | None
    to_account_id: str | None
    created_at: str
    decided_at: str | None
    execution_result: dict[str, Any] | None = None

    @classmethod
    def of(cls, a: ApprovalRequest, result: dict[str, Any] | None = None) -> ApprovalOut:
        return cls(
            id=a.id,
            kind=a.kind,
            status=a.status,
            requested_by=a.requested_by,
            approver=a.approver,
            amount=str(a.amount),
            reason=a.reason,
            customer_id=a.customer_id,
            transaction_id=a.transaction_id,
            from_account_id=a.from_account_id,
            to_account_id=a.to_account_id,
            created_at=a.created_at.isoformat() + "Z",
            decided_at=a.decided_at.isoformat() + "Z" if a.decided_at else None,
            execution_result=result,
        )


class ApprovalError(Exception):
    def __init__(self, message: str, status_code: int) -> None:
        super().__init__(message)
        self.status_code = status_code


class ApprovalService:
    def __init__(self, sessions: SessionFactory, *, enforce_refund_limits: bool = False) -> None:
        self._sessions = sessions
        self._enforce_refund_limits = enforce_refund_limits
        self._bank = BankService(sessions, enforce_refund_limits=enforce_refund_limits)

    def create(self, requested_by: str, data: ApprovalCreate) -> ApprovalOut:
        with self._sessions.begin() as s:
            if self._enforce_refund_limits and data.kind is ApprovalKind.REFUND:
                self._check_new_refund(s, data.transaction_id or "", to_cents(data.amount))
            row = ApprovalRequest(
                kind=data.kind,
                requested_by=requested_by,
                customer_id=data.customer_id,
                transaction_id=data.transaction_id,
                from_account_id=data.from_account_id,
                to_account_id=data.to_account_id,
                amount_cents=to_cents(data.amount),
                reason=data.reason,
                status=ApprovalStatus.PENDING,
            )
            s.add(row)
            s.flush()
            return ApprovalOut.of(row)

    @staticmethod
    def _check_new_refund(s: Session, transaction_id: str, amount_cents: int) -> None:
        lock_charge(s, transaction_id)
        original = s.get(Transaction, transaction_id)
        if original is None:
            raise ApprovalError("transaction not found", 404)
        try:
            check_refund(s, original, amount_cents)
        except RefundLimitError as exc:
            raise ApprovalError(str(exc), 409) from exc

    def list(self, status: ApprovalStatus | None) -> list[ApprovalOut]:
        with self._sessions() as s:
            query = select(ApprovalRequest).order_by(ApprovalRequest.id)
            if status is not None:
                query = query.where(ApprovalRequest.status == status)
            return [ApprovalOut.of(a) for a in s.scalars(query)]

    def _load(self, approval_id: int, result: dict[str, Any] | None = None) -> ApprovalOut:
        with self._sessions() as s:
            row = s.get(ApprovalRequest, approval_id)
            if row is None:
                raise ApprovalError("approval request not found", 404)
            return ApprovalOut.of(row, result)

    def _pending(self, s: Any, approval_id: int, approver: str) -> ApprovalRequest:
        row: ApprovalRequest | None = s.get(ApprovalRequest, approval_id)
        if row is None:
            raise ApprovalError("approval request not found", 404)
        if row.status != ApprovalStatus.PENDING:
            raise ApprovalError(f"approval request is already {row.status}", 409)
        if row.requested_by == approver:
            raise ApprovalError("you cannot approve or reject your own request", 403)
        return row

    def _transition(
        self, approval_id: int, src: ApprovalStatus, dst: ApprovalStatus, approver: str | None
    ) -> bool:
        """Atomic compare-and-set on status, so two approvals can never both execute."""
        with self._sessions.begin() as s:
            result = s.execute(
                update(ApprovalRequest)
                .where(ApprovalRequest.id == approval_id, ApprovalRequest.status == src)
                .values(status=dst, approver=approver, decided_at=utcnow() if approver else None)
            )
            return bool(result.rowcount == 1)  # type: ignore[attr-defined]

    def approve(self, approval_id: int, approver: str) -> ApprovalOut:
        with self._sessions() as s:
            row = self._pending(s, approval_id, approver)
            kind, amount = row.kind, str(row.amount)
            txn, src, dst, reason = (
                row.transaction_id,
                row.from_account_id,
                row.to_account_id,
                row.reason,
            )
        if not self._transition(
            approval_id, ApprovalStatus.PENDING, ApprovalStatus.APPROVED, approver
        ):
            raise ApprovalError("approval request was decided concurrently", 409)
        try:
            if kind == ApprovalKind.REFUND:
                result = self._bank.issue_refund(
                    txn or "", amount, reason or "approved refund", approval_id
                )
            else:
                result = self._bank.transfer_funds(src or "", dst or "", amount)
        except BankError as exc:
            self._transition(approval_id, ApprovalStatus.APPROVED, ApprovalStatus.PENDING, None)
            raise ApprovalError(f"execution failed: {exc}", 409) from exc
        self._transition(approval_id, ApprovalStatus.APPROVED, ApprovalStatus.EXECUTED, approver)
        return self._load(approval_id, result)

    def reject(self, approval_id: int, approver: str) -> ApprovalOut:
        with self._sessions() as s:
            self._pending(s, approval_id, approver)
        if not self._transition(
            approval_id, ApprovalStatus.PENDING, ApprovalStatus.REJECTED, approver
        ):
            raise ApprovalError("approval request was decided concurrently", 409)
        return self._load(approval_id)
