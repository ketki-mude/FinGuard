"""Ownership lookups against the bank database (read-only)."""

from __future__ import annotations

from sqlalchemy import func, select

from bank_data.db import SessionFactory
from bank_data.models import Account, Card, Customer, Transaction, from_cents
from bank_data.refunds import refund_state
from common.ownership import RefundRequestInfo, TransactionInfo


class SqlOwnershipStore:
    def __init__(self, sessions: SessionFactory) -> None:
        self._sessions = sessions

    def customer_exists(self, customer_id: str) -> bool:
        with self._sessions() as s:
            return s.get(Customer, customer_id) is not None

    def account_owner(self, account_id: str) -> str | None:
        with self._sessions() as s:
            return s.scalar(select(Account.customer_id).where(Account.id == account_id))

    def card_owner(self, card_id: str) -> str | None:
        with self._sessions() as s:
            return s.scalar(
                select(Account.customer_id)
                .join(Card, Card.account_id == Account.id)
                .where(Card.id == card_id)
            )

    def transaction(self, transaction_id: str) -> TransactionInfo | None:
        with self._sessions() as s:
            row = s.execute(
                select(Account.customer_id, Transaction.account_id, Transaction.amount_cents)
                .join(Account, Account.id == Transaction.account_id)
                .where(Transaction.id == transaction_id)
            ).first()
            if row is None:
                return None
            state = refund_state(s, transaction_id)
        r = state.request
        return TransactionInfo(
            owner=row[0],
            account_id=row[1],
            amount=from_cents(row[2]),
            refunded=from_cents(state.refunded_cents),
            refund_request=None
            if r is None
            else RefundRequestInfo(r.id, r.requested_by, str(r.status), r.amount),
        )

    def customer_email(self, customer_id: str) -> str | None:
        with self._sessions() as s:
            return s.scalar(select(Customer.email).where(Customer.id == customer_id))

    def email_owner(self, address: str) -> str | None:
        with self._sessions() as s:
            return s.scalar(
                select(Customer.id).where(func.lower(Customer.email) == address.strip().lower())
            )
