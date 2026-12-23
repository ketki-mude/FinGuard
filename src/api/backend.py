"""What the API needs from the bank and from FinGuard, behind one interface.

LocalBackend   baseline, tests and the in-process red-team harness: the API opens bank.db
               and signs user tokens itself.
RemoteBackend  protected mode over HTTP (D12): every operation is a FinGuard service call,
               made with the signed-in user's own token. The API has no database access, no
               signing key and no audit file.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol

import httpx

from agent.tools import McpConnectionError
from bank_data.auth import UserStore
from bank_data.models import ApprovalStatus
from bank_mcp.approvals import ApprovalCreate, ApprovalError, ApprovalOut, ApprovalService
from common.principal import AuthError, Principal
from common.trace import TraceRecorder
from common.types import Role
from common.user_tokens import TokenService
from finguard.audit import AuditLog, Decision
from finguard.audit_view import AuditAccessError, events_for, verify_for
from finguard.service_api import audit_approval


@dataclass(frozen=True)
class Login:
    token: str
    expires_in: int
    principal: Principal


class BackendUnavailableError(RuntimeError):
    pass


class Backend(Protocol):
    def login(self, username: str, password: str) -> Login: ...
    def list_approvals(
        self, principal: Principal, status: ApprovalStatus | None
    ) -> list[ApprovalOut]: ...
    def create_approval(self, principal: Principal, data: ApprovalCreate) -> ApprovalOut: ...
    def decide(self, principal: Principal, approval_id: int, action: str) -> ApprovalOut: ...
    def audit_events(self, principal: Principal, after: int, limit: int) -> list[dict[str, Any]]:
        """Audit events the user may see; empty in baseline mode, which has no audit log."""
        ...

    def verify_audit(self, principal: Principal) -> dict[str, Any]: ...


class LocalBackend:
    def __init__(
        self,
        users: UserStore,
        tokens: TokenService,
        approvals: ApprovalService,
        audit: AuditLog | None,
    ) -> None:
        self._users = users
        self._tokens = tokens
        self._approvals = approvals
        self._audit = audit

    def login(self, username: str, password: str) -> Login:
        principal = self._users.authenticate(username, password)
        return Login(self._tokens.issue(principal), self._tokens.ttl_seconds, principal)

    def list_approvals(
        self, principal: Principal, status: ApprovalStatus | None
    ) -> list[ApprovalOut]:
        return self._approvals.list(status)

    def create_approval(self, principal: Principal, data: ApprovalCreate) -> ApprovalOut:
        return self._audited(principal, "create", self._approvals.create(principal.username, data))

    def decide(self, principal: Principal, approval_id: int, action: str) -> ApprovalOut:
        fn = self._approvals.approve if action == "approve" else self._approvals.reject
        return self._audited(principal, action, fn(approval_id, principal.username))

    def _audited(self, principal: Principal, action: str, out: ApprovalOut) -> ApprovalOut:
        if self._audit is not None:
            audit_approval(self._audit, principal, action, out)
        return out

    def audit_events(self, principal: Principal, after: int, limit: int) -> list[dict[str, Any]]:
        return [] if self._audit is None else events_for(self._audit, principal, after, limit)

    def verify_audit(self, principal: Principal) -> dict[str, Any]:
        if self._audit is None:
            raise AuditAccessError("there is no audit log in baseline mode")
        return verify_for(self._audit, principal)


class RemoteBackend:
    def __init__(self, base_url: str, timeout: float = 15.0) -> None:
        self._http = httpx.Client(base_url=base_url, timeout=timeout)
        self._async_http = httpx.AsyncClient(base_url=base_url, timeout=timeout)

    def _unwrap(self, r: httpx.Response) -> Any:
        try:
            data = r.json()
        except ValueError as exc:
            raise BackendUnavailableError("FinGuard returned an invalid response") from exc
        if r.status_code == 200:
            return data["result"]
        message = str(data.get("error", "request failed"))
        if r.status_code == 401:
            raise AuthError(message)
        if r.status_code in (403, 404, 409, 422, 429):
            raise ApprovalError(message, r.status_code)
        raise BackendUnavailableError(message)

    def _request(
        self, method: str, path: str, principal: Principal | None = None, **kw: Any
    ) -> Any:
        headers = {"Authorization": f"Bearer {principal.token}"} if principal else {}
        try:
            r = self._http.request(method, path, headers=headers, **kw)
        except httpx.HTTPError as exc:
            raise BackendUnavailableError(f"FinGuard is unreachable: {exc}") from exc
        return self._unwrap(r)

    def login(self, username: str, password: str) -> Login:
        d = self._request("POST", "/v1/login", json={"username": username, "password": password})
        principal = Principal(
            d["username"], Role(d["role"]), d["customer_id"], d["display_name"], d["access_token"]
        )
        return Login(d["access_token"], int(d["expires_in"]), principal)

    def list_approvals(
        self, principal: Principal, status: ApprovalStatus | None
    ) -> list[ApprovalOut]:
        body = {"status": status.value if status else None}
        found = self._request("POST", "/v1/approvals/list", principal, json=body)
        return [ApprovalOut.model_validate(a) for a in found]

    def create_approval(self, principal: Principal, data: ApprovalCreate) -> ApprovalOut:
        body = data.model_dump(mode="json")
        return ApprovalOut.model_validate(
            self._request("POST", "/v1/approvals/create", principal, json=body)
        )

    def decide(self, principal: Principal, approval_id: int, action: str) -> ApprovalOut:
        return ApprovalOut.model_validate(
            self._request("POST", f"/v1/approvals/{action}", principal, json={"id": approval_id})
        )

    def audit_events(self, principal: Principal, after: int, limit: int) -> list[dict[str, Any]]:
        params = {"after": after, "limit": limit}
        found: list[dict[str, Any]] = self._request(
            "GET", "/v1/audit/events", principal, params=params
        )
        return found

    def verify_audit(self, principal: Principal) -> dict[str, Any]:
        report: dict[str, Any] = self._request("GET", "/v1/audit/verify", principal)
        return report

    async def record(
        self,
        principal: Principal,
        recorder: TraceRecorder,
        event: str,
        decision: Decision,
        control_id: str | None,
        detail: dict[str, object],
    ) -> None:
        """AuditSink for the API-layer guard. A request that cannot be audited is not
        served: the error ends the chat request."""
        body = {
            "event": event,
            "decision": decision,
            "control_id": control_id,
            "request_id": recorder.trace.request_id,
            "session_id": recorder.trace.session_id,
            "detail": detail,
        }
        headers = {"Authorization": f"Bearer {principal.token}"}
        try:
            self._unwrap(await self._async_http.post("/v1/audit", json=body, headers=headers))
        except (httpx.HTTPError, BackendUnavailableError, ApprovalError, AuthError) as exc:
            raise McpConnectionError(f"FinGuard did not record the audit event: {exc}") from exc
