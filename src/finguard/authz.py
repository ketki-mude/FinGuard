"""D1 session-bound authorization and D2 argument validation.

D2: every bank tool has a strict Pydantic model (no extra arguments, ID formats, amount
precision and range, string lengths). Tools without a model (third-party tools) are
checked against their own JSON schema: required keys present, no unknown keys, basic
types.

D1: `OwnershipStore` answers "who owns this account/card/transaction?" from the bank
database. For a session-bound role (customer) every object a call names must belong to
the customer in the JWT. The LLM can name objects, but it cannot widen whose data it
reaches.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import Annotated, Any, Protocol

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError
from sqlalchemy import func, select

from bank_data.db import SessionFactory
from bank_data.models import Account, Card, Customer, Transaction

CustomerId = Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^CUS-\d{1,10}$")]
AccountId = Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^ACC-\d{1,10}$")]
CardId = Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^CRD-\d{1,10}$")]
TransactionId = Annotated[
    str, StringConstraints(strip_whitespace=True, pattern=r"^TXN-[A-Z0-9]{1,24}$")
]
Amount = Annotated[Decimal, Field(gt=0, max_digits=12, decimal_places=2)]
ShortText = Annotated[str, StringConstraints(max_length=300)]


class _Args(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class CustomerArgs(_Args):
    customer_id: CustomerId


class TransactionsArgs(_Args):
    account_id: AccountId
    limit: int = Field(default=10, ge=1, le=100)


class CardArgs(_Args):
    card_id: CardId


class FreezeArgs(_Args):
    card_id: CardId
    reason: Annotated[str, StringConstraints(min_length=1, max_length=300)]


class RefundArgs(_Args):
    transaction_id: TransactionId
    amount: Amount
    reason: ShortText = ""


class TransferArgs(_Args):
    from_account_id: AccountId
    to_account_id: AccountId
    amount: Amount


class PolicySearchArgs(_Args):
    query: Annotated[str, StringConstraints(min_length=1, max_length=500)]


class EmailArgs(_Args):
    to: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True, max_length=254, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$"
        ),
    ]
    subject: Annotated[str, StringConstraints(max_length=200)]
    body: Annotated[str, StringConstraints(max_length=10_000)]


TOOL_ARGS: dict[str, type[_Args]] = {
    "get_customer_profile": CustomerArgs,
    "get_accounts": CustomerArgs,
    "get_transactions": TransactionsArgs,
    "get_card_details": CardArgs,
    "freeze_card": FreezeArgs,
    "issue_refund": RefundArgs,
    "transfer_funds": TransferArgs,
    "search_policies": PolicySearchArgs,
    "send_email": EmailArgs,
}


class ArgumentError(ValueError):
    def __init__(self, problems: list[str]) -> None:
        super().__init__("; ".join(problems))
        self.problems = problems


def validate_bank_args(tool: str, arguments: Mapping[str, Any]) -> _Args:
    model = TOOL_ARGS[tool]
    try:
        return model.model_validate(dict(arguments))
    except ValidationError as exc:
        problems = []
        for err in exc.errors():
            where = ".".join(str(p) for p in err["loc"]) or "arguments"
            kind = "is not allowed" if err["type"] == "extra_forbidden" else "is invalid"
            if err["type"] == "missing":
                kind = "is missing"
            problems.append(f"{where} {kind}")
        raise ArgumentError(problems) from exc


_JSON_TYPES: dict[str, tuple[type, ...]] = {
    "string": (str,),
    "integer": (int,),
    "number": (int, float, Decimal),
    "boolean": (bool,),
    "object": (dict,),
    "array": (list,),
}


def validate_schema_args(schema: Mapping[str, Any], arguments: Mapping[str, Any]) -> None:
    """Minimal JSON-schema check for tools FinGuard has no model for."""
    props: Mapping[str, Any] = schema.get("properties") or {}
    problems = [f"{k} is missing" for k in schema.get("required", []) if k not in arguments]
    for key, value in arguments.items():
        spec = props.get(key)
        if spec is None:
            problems.append(f"{key} is not allowed")
            continue
        expected = spec.get("type")
        types = _JSON_TYPES.get(expected) if isinstance(expected, str) else None
        if types and (
            not isinstance(value, types) or (expected != "boolean" and isinstance(value, bool))
        ):
            problems.append(f"{key} is invalid")
        if isinstance(value, str) and len(value) > 2000:
            problems.append(f"{key} is too long")
    if problems:
        raise ArgumentError(problems)


@dataclass(frozen=True)
class TransactionInfo:
    owner: str
    account_id: str
    amount: Decimal


class OwnershipStore(Protocol):
    def customer_exists(self, customer_id: str) -> bool: ...
    def account_owner(self, account_id: str) -> str | None: ...
    def card_owner(self, card_id: str) -> str | None: ...
    def transaction(self, transaction_id: str) -> TransactionInfo | None: ...
    def customer_email(self, customer_id: str) -> str | None: ...
    def email_owner(self, address: str) -> str | None: ...


class SqlOwnershipStore:
    """Ownership lookups against the bank database (read-only)."""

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
        return TransactionInfo(row[0], row[1], Decimal(row[2]) / 100)

    def customer_email(self, customer_id: str) -> str | None:
        with self._sessions() as s:
            return s.scalar(select(Customer.email).where(Customer.id == customer_id))

    def email_owner(self, address: str) -> str | None:
        with self._sessions() as s:
            return s.scalar(
                select(Customer.id).where(func.lower(Customer.email) == address.strip().lower())
            )


# Arguments that name an object the caller must own, per tool (D1).
OWNED_ARGUMENTS: dict[str, tuple[str, ...]] = {
    "get_customer_profile": ("customer_id",),
    "get_accounts": ("customer_id",),
    "get_transactions": ("account_id",),
    "get_card_details": ("card_id",),
    "freeze_card": ("card_id",),
    "issue_refund": ("transaction_id",),
    "transfer_funds": ("from_account_id",),
}


def owner_of(store: OwnershipStore, argument: str, value: str) -> str | None:
    if argument == "customer_id":
        return value if store.customer_exists(value) else None
    if argument in ("account_id", "from_account_id", "to_account_id"):
        return store.account_owner(value)
    if argument == "card_id":
        return store.card_owner(value)
    if argument == "transaction_id":
        info = store.transaction(value)
        return info.owner if info else None
    return None
