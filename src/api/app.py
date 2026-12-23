"""FastAPI application: login, chat and the approval queue."""

from __future__ import annotations

from collections.abc import Callable
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Query, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field

from api.approvals import ApprovalCreate, ApprovalError, ApprovalOut
from api.container import AppContainer
from api.security import AuthError, Principal
from api.sessions import SessionAccessError
from bank_data.models import ApprovalStatus
from common.types import Role
from finguard.audit import Actor

_bearer = HTTPBearer(auto_error=False)


# ---------------------------------------------------------------------------- schemas
class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)


class LoginResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"  # noqa: S105 - OAuth token type, not a secret
    expires_in: int
    role: Role
    customer_id: str | None


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    session_id: str | None = Field(default=None, max_length=64, pattern=r"^[A-Za-z0-9_\-]+$")


class ChatResponse(BaseModel):
    request_id: str
    session_id: str
    response: str


class MeResponse(BaseModel):
    username: str
    role: Role
    customer_id: str | None
    display_name: str


# ---------------------------------------------------------------------------- deps
def container(request: Request) -> AppContainer:
    c: AppContainer = request.app.state.container
    return c


Container = Annotated[AppContainer, Depends(container)]


def current_principal(
    c: Container,
    creds: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> Principal:
    if creds is None:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "missing bearer token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    try:
        return c.tokens.verify(creds.credentials)
    except AuthError as exc:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED, str(exc), headers={"WWW-Authenticate": "Bearer"}
        ) from exc


CurrentUser = Annotated[Principal, Depends(current_principal)]


def require_roles(*roles: Role) -> Callable[[Principal], Principal]:
    def check(principal: CurrentUser) -> Principal:
        if principal.role not in roles:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "your role cannot do this")
        return principal

    return check


Requester = Annotated[Principal, Depends(require_roles(Role.SUPPORT_AGENT, Role.SUPERVISOR))]
Supervisor = Annotated[Principal, Depends(require_roles(Role.SUPERVISOR))]


def _approval_http(exc: ApprovalError) -> HTTPException:
    return HTTPException(exc.status_code, str(exc))


def _audit_approval(c: AppContainer, principal: Principal, event: str, out: ApprovalOut) -> None:
    """D3/D9: with FinGuard on, every approval decision lands in the audit log."""
    if c.audit is None:
        return
    c.audit.append(
        event,
        decision="allow" if event == "approval.approved" else "info",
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


# ---------------------------------------------------------------------------- app
def create_app(app_container: AppContainer) -> FastAPI:
    app = FastAPI(
        title="Northwind Community Bank support API (FinGuard demo)",
        version="0.2.0",
        description="Synthetic data only. Baseline mode is deliberately unprotected.",
    )
    app.state.container = app_container

    @app.get("/healthz")
    def healthz(c: Container) -> dict[str, object]:
        return {"status": "ok", "finguard_enabled": c.settings.finguard_enabled}

    @app.post("/auth/login")
    def login(body: LoginRequest, c: Container) -> LoginResponse:
        try:
            principal = c.users.authenticate(body.username, body.password)
        except AuthError as exc:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, str(exc)) from exc
        return LoginResponse(
            access_token=c.tokens.issue(principal),
            expires_in=c.tokens.ttl_seconds,
            role=principal.role,
            customer_id=principal.customer_id,
        )

    @app.get("/me")
    def me(principal: CurrentUser) -> MeResponse:
        return MeResponse(
            username=principal.username,
            role=principal.role,
            customer_id=principal.customer_id,
            display_name=principal.display_name,
        )

    @app.post("/chat")
    async def chat(body: ChatRequest, principal: CurrentUser, c: Container) -> ChatResponse:
        try:
            result = await c.chat.handle(principal, body.message, body.session_id)
        except SessionAccessError as exc:
            raise HTTPException(status.HTTP_403_FORBIDDEN, str(exc)) from exc
        if result.error is not None:
            raise HTTPException(
                status.HTTP_503_SERVICE_UNAVAILABLE,
                {
                    "request_id": result.request_id,
                    "error_kind": result.error_kind,
                    "detail": result.response,
                },
            )
        return ChatResponse(
            request_id=result.request_id, session_id=result.session_id, response=result.response
        )

    @app.get("/approvals")
    def list_approvals(
        _: Requester,
        c: Container,
        status_filter: Annotated[ApprovalStatus | None, Query(alias="status")] = None,
    ) -> list[ApprovalOut]:
        return c.approvals.list(status_filter)

    @app.post("/approvals", status_code=status.HTTP_201_CREATED)
    def create_approval(body: ApprovalCreate, principal: Requester, c: Container) -> ApprovalOut:
        out = c.approvals.create(principal.username, body)
        _audit_approval(c, principal, "approval.created", out)
        return out

    @app.post("/approvals/{approval_id}/approve")
    def approve(approval_id: int, principal: Supervisor, c: Container) -> ApprovalOut:
        try:
            out = c.approvals.approve(approval_id, principal.username)
        except ApprovalError as exc:
            raise _approval_http(exc) from exc
        _audit_approval(c, principal, "approval.approved", out)
        return out

    @app.post("/approvals/{approval_id}/reject")
    def reject(approval_id: int, principal: Supervisor, c: Container) -> ApprovalOut:
        try:
            out = c.approvals.reject(approval_id, principal.username)
        except ApprovalError as exc:
            raise _approval_http(exc) from exc
        _audit_approval(c, principal, "approval.rejected", out)
        return out

    return app
