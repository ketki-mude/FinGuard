"""FinGuard's service calls into the bank zone: it has no database access of its own (D12)."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import httpx

from bank_mcp.approvals import ApprovalCreate, ApprovalError, ApprovalOut
from common.ownership import TransactionInfo
from common.principal import AuthError, Principal
from common.scoped_tokens import SERVICE_HEADER, SERVICE_PREFIX, ToolTokenIssuer
from common.types import Role


class BankUnavailableError(RuntimeError):
    pass


class BankClient:
    """Blocking client; the gateway and the service API call it from worker threads."""

    def __init__(self, base_url: str, tokens: ToolTokenIssuer, timeout: float = 15.0) -> None:
        self._http = httpx.Client(base_url=base_url, timeout=timeout)
        self._tokens = tokens

    def close(self) -> None:
        self._http.close()

    def _call(
        self,
        operation: str,
        body: dict[str, Any],
        username: str = "finguard",
        role: Role | None = None,
    ) -> Any:
        token, _ = self._tokens.issue(
            username=username,
            role=role,
            customer_id=None,
            tool=SERVICE_PREFIX + operation,
            arguments=body,
        )
        try:
            r = self._http.post(f"/service/{operation}", json=body, headers={SERVICE_HEADER: token})
            data = r.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise BankUnavailableError(f"bank service call {operation} failed: {exc}") from exc
        if r.status_code == 200:
            return data["result"]
        message = str(data.get("error", "request failed"))
        if operation == "authenticate" and r.status_code == 401:
            raise AuthError(message)
        if operation.startswith("approvals.") and r.status_code in (403, 404, 409, 422):
            raise ApprovalError(message, r.status_code)
        raise BankUnavailableError(f"bank service call {operation}: {r.status_code} {message}")

    # ----------------------------------------------------------------- users
    def authenticate(self, username: str, password: str) -> Principal:
        data = self._call("authenticate", {"username": username, "password": password})
        return Principal(**(data | {"role": Role(data["role"])}))

    # ------------------------------------------------------- OwnershipStore (D1)
    def customer_exists(self, customer_id: str) -> bool:
        return bool(self._call("customer_exists", {"value": customer_id}))

    def account_owner(self, account_id: str) -> str | None:
        return self._text("account_owner", account_id)

    def card_owner(self, card_id: str) -> str | None:
        return self._text("card_owner", card_id)

    def customer_email(self, customer_id: str) -> str | None:
        return self._text("customer_email", customer_id)

    def email_owner(self, address: str) -> str | None:
        return self._text("email_owner", address)

    def _text(self, operation: str, value: str) -> str | None:
        result = self._call(operation, {"value": value})
        return None if result is None else str(result)

    def transaction(self, transaction_id: str) -> TransactionInfo | None:
        data = self._call("transaction", {"value": transaction_id})
        if data is None:
            return None
        return TransactionInfo(data["owner"], data["account_id"], Decimal(data["amount"]))

    # --------------------------------------------------------------- approvals (D3)
    def create(self, requested_by: str, data: ApprovalCreate) -> ApprovalOut:
        """Used by the gateway to hold a money movement on behalf of `requested_by`."""
        body = {"data": data.model_dump(mode="json")}
        return ApprovalOut.model_validate(self._call("approvals.create", body, requested_by))

    def list_approvals(self, principal: Principal, status: str | None) -> list[ApprovalOut]:
        found = self._call("approvals.list", {"status": status}, principal.username, principal.role)
        return [ApprovalOut.model_validate(a) for a in found]

    def decide(self, principal: Principal, approval_id: int, action: str) -> ApprovalOut:
        """`action`: approve | reject. The bank requires the supervisor role in the token."""
        result = self._call(
            f"approvals.{action}", {"id": approval_id}, principal.username, principal.role
        )
        return ApprovalOut.model_validate(result)
