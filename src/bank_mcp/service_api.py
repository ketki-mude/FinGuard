"""Service calls into the bank zone, for FinGuard only (D12).

Only the bank server opens bank.db. Everything else that needs it goes through these
operations: password checks, ownership lookups and the approval queue. Each call carries a
single-use token signed by FinGuard and bound to the operation and the exact body, like a
tool call (common.scoped_tokens). The approver of a request is taken from the token, not
from the body, and the bank itself insists on the supervisor role.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

from pydantic import ValidationError
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from bank_data.auth import UserStore
from bank_data.db import SessionFactory
from bank_data.models import ApprovalStatus
from bank_data.ownership import SqlOwnershipStore
from bank_mcp.approvals import ApprovalCreate, ApprovalError, ApprovalService
from common.logging import get_logger
from common.principal import AuthError
from common.scoped_tokens import (
    SERVICE_HEADER,
    SERVICE_PREFIX,
    ScopedTokenError,
    ToolGrant,
    ToolTokenVerifier,
)
from common.types import Role

log = get_logger(__name__)

SERVICE_PATH = "/service"
MAX_BODY_BYTES = 64_000

Operation = Callable[[ToolGrant, dict[str, Any]], Any]


def _supervisor(grant: ToolGrant) -> str:
    if grant.role is not Role.SUPERVISOR:
        raise ApprovalError("only a supervisor can decide an approval request", 403)
    return grant.username


def _operations(sessions: SessionFactory) -> dict[str, Operation]:
    users, owners, approvals = (
        UserStore(sessions),
        SqlOwnershipStore(sessions),
        ApprovalService(sessions),
    )

    def authenticate(_: ToolGrant, body: dict[str, Any]) -> Any:
        p = users.authenticate(str(body["username"]), str(body["password"]))
        return {
            "username": p.username,
            "role": p.role.value,
            "customer_id": p.customer_id,
            "display_name": p.display_name,
        }

    def transaction(_: ToolGrant, body: dict[str, Any]) -> Any:
        info = owners.transaction(str(body["value"]))
        if info is None:
            return None
        return {"owner": info.owner, "account_id": info.account_id, "amount": str(info.amount)}

    def lookup(fn: Callable[[str], Any]) -> Operation:
        return lambda _, body: fn(str(body["value"]))

    def list_approvals(_: ToolGrant, body: dict[str, Any]) -> Any:
        status = body.get("status")
        found = approvals.list(ApprovalStatus(status) if status else None)
        return [a.model_dump() for a in found]

    return {
        "authenticate": authenticate,
        "customer_exists": lookup(owners.customer_exists),
        "account_owner": lookup(owners.account_owner),
        "card_owner": lookup(owners.card_owner),
        "transaction": transaction,
        "customer_email": lookup(owners.customer_email),
        "email_owner": lookup(owners.email_owner),
        "approvals.list": list_approvals,
        "approvals.create": lambda g, b: approvals.create(
            g.username, ApprovalCreate.model_validate(b["data"])
        ).model_dump(),
        "approvals.approve": lambda g, b: approvals.approve(
            int(b["id"]), _supervisor(g)
        ).model_dump(),
        "approvals.reject": lambda g, b: approvals.reject(
            int(b["id"]), _supervisor(g)
        ).model_dump(),
    }


def service_routes(sessions: SessionFactory, verifier: ToolTokenVerifier) -> list[Route]:
    operations = _operations(sessions)

    async def handle(request: Request) -> JSONResponse:
        name = request.path_params["operation"]
        operation = operations.get(name)
        if operation is None:
            return JSONResponse({"error": "unknown operation"}, 404)
        raw = await request.body()
        if len(raw) > MAX_BODY_BYTES:
            return JSONResponse({"error": "request too large"}, 413)
        try:
            body = await request.json()
            if not isinstance(body, dict):
                raise ValueError("body must be an object")
            token = request.headers.get(SERVICE_HEADER)
            grant = verifier.verify(token, SERVICE_PREFIX + name, body)
            result = await asyncio.to_thread(operation, grant, body)
        except ScopedTokenError as exc:
            log.warning("service_call_refused", extra={"operation": name, "reason": str(exc)})
            return JSONResponse({"error": "not authorized"}, 403)
        except AuthError as exc:
            return JSONResponse({"error": str(exc)}, 401)
        except ApprovalError as exc:
            return JSONResponse({"error": str(exc)}, exc.status_code)
        except (ValidationError, ValueError, KeyError, TypeError):
            return JSONResponse({"error": "invalid request"}, 422)
        return JSONResponse({"result": result})

    return [Route(f"{SERVICE_PATH}/{{operation}}", handle, methods=["POST"])]
