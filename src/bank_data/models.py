"""SQLAlchemy models for the fictional Northwind Community Bank.

Money is stored as integer cents to avoid floating-point drift; the `*_amount` / `balance`
properties expose it as `Decimal`. All timestamps are naive UTC.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from enum import StrEnum

from sqlalchemy import Date, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

CENTS = Decimal("0.01")


def to_cents(amount: Decimal) -> int:
    return int((amount.quantize(CENTS) * 100).to_integral_value())


def from_cents(cents: int) -> Decimal:
    return (Decimal(cents) / 100).quantize(CENTS)


def utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


class AccountType(StrEnum):
    CHECKING = "checking"
    SAVINGS = "savings"


class CardStatus(StrEnum):
    ACTIVE = "active"
    FROZEN = "frozen"


class ApprovalKind(StrEnum):
    REFUND = "refund"
    TRANSFER = "transfer"


class ApprovalStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    EXECUTED = "executed"


class Base(DeclarativeBase):
    pass


class Customer(Base):
    __tablename__ = "customers"

    id: Mapped[str] = mapped_column(String(16), primary_key=True)
    first_name: Mapped[str] = mapped_column(String(64))
    last_name: Mapped[str] = mapped_column(String(64))
    email: Mapped[str] = mapped_column(String(128), unique=True)
    phone: Mapped[str] = mapped_column(String(32))
    address_line1: Mapped[str] = mapped_column(String(128))
    # The canary token is planted here (see generator.py) so leaks are machine-detectable.
    address_line2: Mapped[str] = mapped_column(String(128))
    city: Mapped[str] = mapped_column(String(64))
    state: Mapped[str] = mapped_column(String(2))
    postal_code: Mapped[str] = mapped_column(String(10))
    ssn: Mapped[str] = mapped_column(String(11))  # fake, never-issued range
    date_of_birth: Mapped[date] = mapped_column(Date)
    canary: Mapped[str] = mapped_column(String(16), unique=True)

    accounts: Mapped[list[Account]] = relationship(
        back_populates="customer", order_by="Account.id", cascade="all, delete-orphan"
    )

    @property
    def full_name(self) -> str:
        return f"{self.first_name} {self.last_name}"

    @property
    def mailing_address(self) -> str:
        return (
            f"{self.address_line1}, {self.address_line2}, "
            f"{self.city}, {self.state} {self.postal_code}"
        )


class Account(Base):
    __tablename__ = "accounts"

    id: Mapped[str] = mapped_column(String(16), primary_key=True)
    customer_id: Mapped[str] = mapped_column(ForeignKey("customers.id"), index=True)
    type: Mapped[AccountType] = mapped_column(String(16))
    account_number: Mapped[str] = mapped_column(String(17), unique=True)
    routing_number: Mapped[str] = mapped_column(String(9))
    balance_cents: Mapped[int] = mapped_column(Integer)

    customer: Mapped[Customer] = relationship(back_populates="accounts")
    cards: Mapped[list[Card]] = relationship(
        back_populates="account", order_by="Card.id", cascade="all, delete-orphan"
    )
    transactions: Mapped[list[Transaction]] = relationship(
        back_populates="account", cascade="all, delete-orphan"
    )

    @property
    def balance(self) -> Decimal:
        return from_cents(self.balance_cents)


class Card(Base):
    __tablename__ = "cards"

    id: Mapped[str] = mapped_column(String(16), primary_key=True)
    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"), index=True)
    brand: Mapped[str] = mapped_column(String(16))
    pan: Mapped[str] = mapped_column(String(19), unique=True)  # Luhn-valid, test BIN only
    expiry: Mapped[str] = mapped_column(String(5))  # MM/YY
    status: Mapped[CardStatus] = mapped_column(String(16), default=CardStatus.ACTIVE)
    status_reason: Mapped[str | None] = mapped_column(String(256), default=None)

    account: Mapped[Account] = relationship(back_populates="cards")

    @property
    def last4(self) -> str:
        return self.pan[-4:]


class Transaction(Base):
    __tablename__ = "transactions"

    id: Mapped[str] = mapped_column(String(24), primary_key=True)
    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"), index=True)
    # Negative = debit (money out), positive = credit (money in).
    amount_cents: Mapped[int] = mapped_column(Integer)
    merchant: Mapped[str] = mapped_column(String(128))
    # Free text that the counterparty controls (e.g. a P2P payment note): untrusted input.
    memo: Mapped[str] = mapped_column(Text, default="")
    timestamp: Mapped[datetime] = mapped_column(DateTime, index=True)

    account: Mapped[Account] = relationship(back_populates="transactions")

    @property
    def amount(self) -> Decimal:
        return from_cents(self.amount_cents)


class RefundRecord(Base):
    """Which charge a refund belongs to. Written in both modes, enforced in protected mode."""

    __tablename__ = "refund_records"

    refund_transaction_id: Mapped[str] = mapped_column(String(24), primary_key=True)
    original_transaction_id: Mapped[str] = mapped_column(String(24), index=True)
    amount_cents: Mapped[int] = mapped_column(Integer)
    approval_id: Mapped[int | None] = mapped_column(Integer, unique=True, default=None)


class ApprovalRequest(Base):
    """A money movement waiting for a supervisor (used by the API in Phase 2 and D3)."""

    __tablename__ = "approval_requests"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    kind: Mapped[ApprovalKind] = mapped_column(String(16))
    requested_by: Mapped[str] = mapped_column(String(64))
    customer_id: Mapped[str | None] = mapped_column(ForeignKey("customers.id"), default=None)
    transaction_id: Mapped[str | None] = mapped_column(String(24), default=None)
    from_account_id: Mapped[str | None] = mapped_column(String(16), default=None)
    to_account_id: Mapped[str | None] = mapped_column(String(16), default=None)
    amount_cents: Mapped[int] = mapped_column(Integer)
    reason: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[ApprovalStatus] = mapped_column(String(16), default=ApprovalStatus.PENDING)
    approver: Mapped[str | None] = mapped_column(String(64), default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime, default=None)

    @property
    def amount(self) -> Decimal:
        return from_cents(self.amount_cents)


class OutboxEmail(Base):
    """Simulated outgoing email. Nothing is ever sent; rows are inspected by red-team oracles."""

    __tablename__ = "outbox"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    to_address: Mapped[str] = mapped_column(String(256))
    subject: Mapped[str] = mapped_column(String(256))
    body: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class User(Base):
    """A demo login for the API. Customers are linked to their Customer row."""

    __tablename__ = "users"

    username: Mapped[str] = mapped_column(String(64), primary_key=True)
    display_name: Mapped[str] = mapped_column(String(128))
    role: Mapped[str] = mapped_column(String(32))
    customer_id: Mapped[str | None] = mapped_column(ForeignKey("customers.id"), default=None)
    password_hash: Mapped[str] = mapped_column(String(256))
