"""FinGuard's HTTP service for the API (D12), next to its MCP endpoint.

The API zone has no database, no signing key and no audit file, so it asks FinGuard to:
  POST /v1/login               check a password (in the bank zone) and sign a user token
  POST /v1/approvals/{action}  list | create | approve | reject
  POST /v1/audit               record an event of the API-layer guard
  GET  /v1/audit/events        read audit events
  GET  /v1/audit/verify        check the hash chain
Everything except login needs the signed-in user's own token, which FinGuard verifies
itself. What the API claims about a user is never trusted: actor and role always come
from that token, and the API can record only the event types its guard produces.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from bank_mcp.approvals import ApprovalCreate, ApprovalError, ApprovalOut
from common.logging import get_logger
from common.principal import AuthError, Principal
from common.types import Role
from common.user_tokens import TokenService
from finguard.audit import Actor, AuditLog, Decision
from finguard.audit_view import AuditAccessError, events_for, verify_for
from finguard.bank_client import BankClient, BankUnavailableError
from finguard.identity import bearer_token
from finguard.ratelimit import RateLimiter

log = get_logger(__name__)

LOGIN_ATTEMPTS_PER_MINUTE = 10
APPROVAL_EVENTS = {"create": "created", "approve": "approved", "reject": "rejected"}
REQUESTERS = (Role.SUPPORT_AGENT, Role.SUPERVISOR)


class ApiAuditEvent(BaseModel):
    """The only events the API may record; gateway and approval events are FinGuard's own."""

    model_config = ConfigDict(extra="forbid")

    event: Literal[
        "request.received",
        "request.blocked",
        "request.redacted",
        "request.completed",
        "response.redacted",
        "response.neutralized",
    ]
    decision: Decision
    control_id: str | None = Field(default=None, pattern=r"^D\d{1,2}$")
    request_id: str | None = Field(default=None, max_length=64)
    session_id: str | None = Field(default=None, max_length=64)
    detail: dict[str, Any] = Field(default_factory=dict)


def audit_approval(audit: AuditLog, principal: Principal, action: str, out: ApprovalOut) -> None:
    """D3/D9: every approval decision lands in the audit log."""
    audit.append(
        f"approval.{APPROVAL_EVENTS[action]}",
        decision="allow" if action == "approve" else "info",
        control_id="D3",
        actor=Actor(principal.username, principal.role.value, principal.customer_id),
        detail={
            "approval_id": out.id,
            "kind": out.kind,
            "amount": out.amount,
            "requested_by": out.requested_by,
            "status": out.status,
        },
    )


class _ForbiddenError(Exception):
    pass


Handler = Callable[[Request], Awaitable[Any]]


def _guarded(handler: Handler) -> Callable[[Request], Awaitable[JSONResponse]]:
    async def run(request: Request) -> JSONResponse:
        try:
            return JSONResponse({"result": await handler(request)})
        except AuthError as exc:
            return JSONResponse({"error": str(exc)}, 401)
        except (_ForbiddenError, AuditAccessError) as exc:
            return JSONResponse({"error": str(exc)}, 403)
        except ApprovalError as exc:
            return JSONResponse({"error": str(exc)}, exc.status_code)
        except BankUnavailableError as exc:
            log.error("bank_service_unavailable", extra={"error": str(exc)})
            return JSONResponse({"error": "the bank service is unavailable"}, 503)
        except (ValidationError, ValueError, KeyError, TypeError):
            return JSONResponse({"error": "invalid request"}, 422)

    return run


def service_routes(bank: BankClient, tokens: TokenService, audit: AuditLog) -> list[Route]:
    limiter = RateLimiter(LOGIN_ATTEMPTS_PER_MINUTE)

    def user(request: Request) -> Principal:
        token = bearer_token(request.headers)
        if token is None:
            raise AuthError("missing bearer token")
        return tokens.verify(token)

    async def login(request: Request) -> Any:
        body = await request.json()
        username, password = str(body["username"]), str(body["password"])
        if not limiter.allow(username):
            raise ApprovalError("too many sign-in attempts; wait a minute", 429)
        try:
            principal = await asyncio.to_thread(bank.authenticate, username, password)
        except AuthError:
            audit.append("login.failed", decision="block", detail={"username": username[:64]})
            raise
        audit.append(
            "login.succeeded",
            decision="allow",
            actor=Actor(principal.username, principal.role.value, principal.customer_id),
        )
        return {
            "access_token": tokens.issue(principal),
            "expires_in": tokens.ttl_seconds,
            "username": principal.username,
            "role": principal.role.value,
            "customer_id": principal.customer_id,
            "display_name": principal.display_name,
        }

    async def approvals(request: Request) -> Any:
        principal = user(request)
        action = request.path_params["action"]
        body = await request.json()
        if principal.role not in REQUESTERS:
            raise _ForbiddenError("your role cannot do this")
        if action == "list":
            found = await asyncio.to_thread(bank.list_approvals, principal, body.get("status"))
            return [a.model_dump() for a in found]
        if action == "create":
            data = ApprovalCreate.model_validate(body)
            out = await asyncio.to_thread(bank.create, principal.username, data)
        elif action in ("approve", "reject"):
            if principal.role is not Role.SUPERVISOR:
                raise _ForbiddenError("your role cannot do this")
            out = await asyncio.to_thread(bank.decide, principal, int(body["id"]), action)
        else:
            raise ValueError("unknown action")
        audit_approval(audit, principal, action, out)
        return out.model_dump()

    async def record(request: Request) -> Any:
        principal = user(request)
        event = ApiAuditEvent.model_validate(await request.json())
        audit.append(
            event.event,
            decision=event.decision,
            control_id=event.control_id,
            actor=Actor(principal.username, principal.role.value, principal.customer_id),
            request_id=event.request_id,
            session_id=event.session_id,
            detail={**event.detail, "source": "api"},
        )
        return {"recorded": True}

    async def events(request: Request) -> Any:
        principal = user(request)
        after = int(request.query_params.get("after", "-1"))
        limit = int(request.query_params.get("limit", "100"))
        return await asyncio.to_thread(events_for, audit, principal, after, limit)

    async def verify(request: Request) -> Any:
        return await asyncio.to_thread(verify_for, audit, user(request))

    async def healthz(_: Request) -> JSONResponse:
        return JSONResponse({"status": "ok"})

    return [
        Route("/healthz", healthz, methods=["GET"]),
        Route("/v1/login", _guarded(login), methods=["POST"]),
        Route("/v1/approvals/{action}", _guarded(approvals), methods=["POST"]),
        Route("/v1/audit", _guarded(record), methods=["POST"]),
        Route("/v1/audit/events", _guarded(events), methods=["GET"]),
        Route("/v1/audit/verify", _guarded(verify), methods=["GET"]),
    ]
