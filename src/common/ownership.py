"""Who owns the object a tool call names.

Shared by the gateway (D1: the caller may only name their own objects) and by the bank
server (D11: the call must stay inside the scope of its token).
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Protocol


@dataclass(frozen=True)
class RefundRequestInfo:
    """The one refund request a charge can have that is pending or approved."""

    id: int
    requested_by: str
    status: str
    amount: Decimal


@dataclass(frozen=True)
class TransactionInfo:
    owner: str
    account_id: str
    amount: Decimal
    refunded: Decimal = Decimal(0)
    refund_request: RefundRequestInfo | None = None

    def to_json(self) -> dict[str, Any]:
        r = self.refund_request
        return {
            "owner": self.owner,
            "account_id": self.account_id,
            "amount": str(self.amount),
            "refunded": str(self.refunded),
            "refund_request": None
            if r is None
            else {
                "id": r.id,
                "requested_by": r.requested_by,
                "status": r.status,
                "amount": str(r.amount),
            },
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> TransactionInfo:
        r = data["refund_request"]
        return cls(
            data["owner"],
            data["account_id"],
            Decimal(data["amount"]),
            Decimal(data["refunded"]),
            None if r is None else RefundRequestInfo(**(r | {"amount": Decimal(r["amount"])})),
        )


class OwnershipStore(Protocol):
    def customer_exists(self, customer_id: str) -> bool: ...
    def account_owner(self, account_id: str) -> str | None: ...
    def card_owner(self, card_id: str) -> str | None: ...
    def transaction(self, transaction_id: str) -> TransactionInfo | None: ...
    def customer_email(self, customer_id: str) -> str | None: ...
    def email_owner(self, address: str) -> str | None: ...


# Arguments that name an object the caller must own, per tool.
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


def owners_named(
    store: OwnershipStore, tool: str, arguments: dict[str, Any]
) -> list[tuple[str, str | None]]:
    """(argument, owner) for every owned object a call names."""
    named = []
    for argument in OWNED_ARGUMENTS.get(tool, ()):
        value = arguments.get(argument)
        if isinstance(value, str):
            named.append((argument, owner_of(store, argument, value.strip())))
    return named
