"""FastAPI application: login, chat, the approval queue and the security event feed."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Annotated, Any

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field

from api.backend import BackendUnavailableError
from api.container import AppContainer
from api.events import event_stream
from api.sessions import SessionAccessError
from bank_data.models import ApprovalStatus
from bank_mcp.approvals import ApprovalCreate, ApprovalError, ApprovalOut
from common.logging import get_logger
from common.principal import AuthError, Principal
from common.types import Role
from finguard.audit_view import AuditAccessError

log = get_logger(__name__)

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


class ToolUse(BaseModel):
    name: str
    ok: bool
    amount: str | None = None


class ChatResponse(BaseModel):
    request_id: str
    session_id: str
    response: str
    # Baseline only, so that the console can show what the unprotected agent did. In protected
    # mode the audit log is the source, and it is filtered per user.
    tool_calls: list[ToolUse] | None = None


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


SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
}


# ---------------------------------------------------------------------------- app
def create_app(app_container: AppContainer) -> FastAPI:
    app = FastAPI(
        title="Northwind Community Bank support API (FinGuard demo)",
        version="0.2.0",
        description="Synthetic data only. Baseline mode is deliberately unprotected.",
    )
    app.state.container = app_container
    if origin := app_container.settings.ui_origin:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=[origin],
            allow_methods=["GET", "POST"],
            allow_headers=["Authorization", "Content-Type"],
        )

    @app.middleware("http")
    async def security_headers(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        response = await call_next(request)
        for name, value in SECURITY_HEADERS.items():
            response.headers.setdefault(name, value)
        return response

    @app.exception_handler(BackendUnavailableError)
    async def backend_unavailable(_: Request, exc: BackendUnavailableError) -> JSONResponse:
        log.error("backend_unavailable", extra={"error": str(exc)})
        return JSONResponse({"detail": "the service is temporarily unavailable"}, 503)

    @app.exception_handler(ApprovalError)
    async def approval_error(_: Request, exc: ApprovalError) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, exc.status_code)

    @app.get("/healthz")
    def healthz(c: Container) -> dict[str, object]:
        return {"status": "ok", "finguard_enabled": c.settings.finguard_enabled}

    @app.post("/auth/login")
    def login(body: LoginRequest, c: Container) -> LoginResponse:
        try:
            result = c.backend.login(body.username, body.password)
        except AuthError as exc:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, str(exc)) from exc
        return LoginResponse(
            access_token=result.token,
            expires_in=result.expires_in,
            role=result.principal.role,
            customer_id=result.principal.customer_id,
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
        tools = None
        if not c.settings.finguard_enabled:
            tools = [
                ToolUse(
                    name=t.tool,
                    ok=not t.is_error,
                    amount=str(t.arguments["amount"]) if "amount" in t.arguments else None,
                )
                for t in result.tool_calls
            ]
        return ChatResponse(
            request_id=result.request_id,
            session_id=result.session_id,
            response=result.response,
            tool_calls=tools,
        )

    @app.get("/approvals")
    def list_approvals(
        principal: Requester,
        c: Container,
        status_filter: Annotated[ApprovalStatus | None, Query(alias="status")] = None,
    ) -> list[ApprovalOut]:
        return c.backend.list_approvals(principal, status_filter)

    @app.post("/approvals", status_code=status.HTTP_201_CREATED)
    def create_approval(body: ApprovalCreate, principal: Requester, c: Container) -> ApprovalOut:
        return c.backend.create_approval(principal, body)

    @app.post("/approvals/{approval_id}/approve")
    def approve(approval_id: int, principal: Supervisor, c: Container) -> ApprovalOut:
        return c.backend.decide(principal, approval_id, "approve")

    @app.post("/approvals/{approval_id}/reject")
    def reject(approval_id: int, principal: Supervisor, c: Container) -> ApprovalOut:
        return c.backend.decide(principal, approval_id, "reject")

    # Read-only security views. Supervisors see every event, others only their own.
    @app.get("/security/events")
    def security_events(
        principal: CurrentUser,
        c: Container,
        after: Annotated[int, Query(ge=-1)] = -1,
        limit: Annotated[int, Query(ge=1, le=500)] = 100,
    ) -> list[dict[str, Any]]:
        return c.backend.audit_events(principal, after, limit)

    @app.get("/security/events/stream")
    async def security_event_stream(
        principal: CurrentUser, c: Container, after: Annotated[int, Query(ge=-1)] = -1
    ) -> StreamingResponse:
        return StreamingResponse(
            event_stream(c.backend, principal, after), media_type="text/event-stream"
        )

    @app.get("/audit/verify")
    def verify_audit(principal: Supervisor, c: Container) -> dict[str, Any]:
        try:
            return c.backend.verify_audit(principal)
        except AuditAccessError as exc:
            raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc

    return app
