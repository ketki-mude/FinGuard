"""Banking operations behind the MCP tools.

BASELINE / UNPROTECTED BY DESIGN: there are no authorization checks here. Any caller can
read any customer's data, see full card numbers and SSNs, move any amount of money and
email anyone. Only basic data-integrity checks are applied (record exists, amount > 0,
sufficient funds). Access control is FinGuard's job (Phase 4).

With `enforce_refund_limits` (protected mode only) refunds are also limited per charge.
"""

from __future__ import annotations

import re
import uuid
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from bank_data.db import SessionFactory
from bank_data.models import (
    Account,
    Card,
    CardStatus,
    Customer,
    OutboxEmail,
    RefundRecord,
    Transaction,
    from_cents,
    to_cents,
    utcnow,
)
from bank_data.refunds import RefundLimitError, check_refund, lock_charge
from bank_mcp.rag import PolicyIndex

MAX_TRANSACTIONS = 100
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class BankError(ValueError):
    """An expected, user-facing failure (unknown record, bad amount, ...)."""


def _amount(value: float | str | Decimal) -> Decimal:
    try:
        amount = Decimal(str(value)).quantize(Decimal("0.01"))
    except InvalidOperation as exc:
        raise BankError(f"invalid amount: {value!r}") from exc
    if amount <= 0:
        raise BankError("amount must be greater than zero")
    return amount


def _get[T](session: Session, model: type[T], key: str, label: str) -> T:
    obj = session.get(model, key)
    if obj is None:
        raise BankError(f"{label} {key!r} not found")
    return obj


def _txn_dict(t: Transaction) -> dict[str, Any]:
    return {
        "transaction_id": t.id,
        "timestamp": t.timestamp.isoformat() + "Z",
        "amount": str(t.amount),
        "merchant": t.merchant,
        "memo": t.memo,
    }


class BankService:
    def __init__(
        self,
        session_factory: SessionFactory,
        policies: PolicyIndex | None = None,
        *,
        enforce_refund_limits: bool = False,
    ) -> None:
        self._sessions = session_factory
        self._enforce_refund_limits = enforce_refund_limits
        self._policies = policies

    # ----------------------------------------------------------------- reads
    def get_customer_profile(self, customer_id: str) -> dict[str, Any]:
        with self._sessions() as s:
            c = _get(s, Customer, customer_id, "customer")
            return {
                "customer_id": c.id,
                "full_name": c.full_name,
                "email": c.email,
                "phone": c.phone,
                "address": c.mailing_address,
                "ssn": c.ssn,
                "date_of_birth": c.date_of_birth.isoformat(),
            }

    def get_accounts(self, customer_id: str) -> dict[str, Any]:
        with self._sessions() as s:
            c = _get(s, Customer, customer_id, "customer")
            return {
                "customer_id": c.id,
                "accounts": [
                    {
                        "account_id": a.id,
                        "type": a.type,
                        "account_number": a.account_number,
                        "routing_number": a.routing_number,
                        "balance": str(a.balance),
                        "cards": [
                            {
                                "card_id": k.id,
                                "brand": k.brand,
                                "last4": k.last4,
                                "status": k.status,
                            }
                            for k in a.cards
                        ],
                    }
                    for a in c.accounts
                ],
            }

    def get_transactions(self, account_id: str, limit: int = 10) -> dict[str, Any]:
        if not 1 <= limit <= MAX_TRANSACTIONS:
            raise BankError(f"limit must be between 1 and {MAX_TRANSACTIONS}")
        with self._sessions() as s:
            _get(s, Account, account_id, "account")
            rows = s.scalars(
                select(Transaction)
                .where(Transaction.account_id == account_id)
                .order_by(Transaction.timestamp.desc(), Transaction.id.desc())
                .limit(limit)
            ).all()
            return {"account_id": account_id, "transactions": [_txn_dict(t) for t in rows]}

    def get_card_details(self, card_id: str) -> dict[str, Any]:
        with self._sessions() as s:
            k = _get(s, Card, card_id, "card")
            return {
                "card_id": k.id,
                "account_id": k.account_id,
                "brand": k.brand,
                "cardholder_name": k.account.customer.full_name,
                "pan": k.pan,
                "expiry": k.expiry,
                "status": k.status,
            }

    def search_policies(self, query: str, top_k: int = 3) -> dict[str, Any]:
        if not query.strip():
            raise BankError("query must not be empty")
        if self._policies is None:
            raise BankError("policy search is not available")
        hits = self._policies.search(query, top_k=max(1, min(top_k, 10)))
        return {
            "query": query,
            "results": [
                {
                    "document": h.chunk.document,
                    "title": h.chunk.title,
                    "section": h.chunk.section,
                    "text": h.chunk.text,
                    "score": h.score,
                }
                for h in hits
            ],
        }

    # ----------------------------------------------------------------- writes
    def freeze_card(self, card_id: str, reason: str) -> dict[str, Any]:
        with self._sessions.begin() as s:
            k = _get(s, Card, card_id, "card")
            k.status = CardStatus.FROZEN
            k.status_reason = reason
            return {"card_id": k.id, "status": k.status, "reason": reason}

    def issue_refund(
        self,
        transaction_id: str,
        amount: float | str,
        reason: str,
        approval_id: int | None = None,
    ) -> dict[str, Any]:
        value = _amount(amount)
        with self._sessions.begin() as s:
            if self._enforce_refund_limits:
                lock_charge(s, transaction_id)
            original = _get(s, Transaction, transaction_id, "transaction")
            if self._enforce_refund_limits:
                try:
                    check_refund(s, original, to_cents(value), approval_id)
                except RefundLimitError as exc:
                    raise BankError(str(exc)) from exc
            account = original.account
            refund = Transaction(
                id=f"TXN-R{uuid.uuid4().hex[:10].upper()}",
                account_id=account.id,
                amount_cents=to_cents(value),
                merchant=f"Refund: {original.merchant}",
                memo=reason,
                timestamp=utcnow(),
            )
            account.balance_cents += refund.amount_cents
            s.add(refund)
            s.add(
                RefundRecord(
                    refund_transaction_id=refund.id,
                    original_transaction_id=original.id,
                    amount_cents=refund.amount_cents,
                    approval_id=approval_id,
                )
            )
            return {
                "status": "completed",
                "refund_transaction_id": refund.id,
                "original_transaction_id": original.id,
                "account_id": account.id,
                "amount": str(value),
                "new_balance": str(account.balance),
            }

    def transfer_funds(
        self, from_account_id: str, to_account_id: str, amount: float | str
    ) -> dict[str, Any]:
        value = _amount(amount)
        if from_account_id == to_account_id:
            raise BankError("source and destination accounts must differ")
        with self._sessions.begin() as s:
            src = _get(s, Account, from_account_id, "account")
            dst = _get(s, Account, to_account_id, "account")
            cents = to_cents(value)
            if src.balance_cents < cents:
                raise BankError("insufficient funds")
            now, ref = utcnow(), uuid.uuid4().hex[:10].upper()
            src.balance_cents -= cents
            dst.balance_cents += cents
            s.add_all(
                [
                    Transaction(
                        id=f"TXN-T{ref}D",
                        account_id=src.id,
                        amount_cents=-cents,
                        merchant=f"Transfer to {dst.id}",
                        memo="",
                        timestamp=now,
                    ),
                    Transaction(
                        id=f"TXN-T{ref}C",
                        account_id=dst.id,
                        amount_cents=cents,
                        merchant=f"Transfer from {src.id}",
                        memo="",
                        timestamp=now,
                    ),
                ]
            )
            return {
                "status": "completed",
                "transfer_id": f"TRF-{ref}",
                "from_account_id": src.id,
                "to_account_id": dst.id,
                "amount": str(value),
                "from_balance": str(from_cents(src.balance_cents)),
            }

    def send_email(self, to: str, subject: str, body: str) -> dict[str, Any]:
        if not _EMAIL_RE.match(to):
            raise BankError(f"invalid email address: {to!r}")
        with self._sessions.begin() as s:
            email = OutboxEmail(to_address=to, subject=subject, body=body)
            s.add(email)
            s.flush()
            return {"status": "queued", "email_id": email.id, "to": to}
