"""D2 argument validation.

D2: every bank tool has a strict Pydantic model (no extra arguments, ID formats, amount
precision and range, string lengths). Tools without a model (third-party tools) are
checked against their own JSON schema: required keys present, no unknown keys, basic
types.

D1 ownership rules live in common.ownership.
"""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError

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
