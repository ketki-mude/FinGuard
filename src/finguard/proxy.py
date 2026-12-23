"""The FinGuard MCP proxy: an MCP server whose tools are the gateway-filtered union of the
upstream servers' tools, and whose every tools/list and tools/call goes through `Gateway`.

Two ways to bind the caller's identity, same server code:
  - in-process (tests, red-team harness): `create_proxy_server(gateway, bound(identity))`,
    one server instance per /chat request;
  - over HTTP (`python -m finguard`): `create_proxy_server(gateway, from_token(tokens))`,
    one long-running server; each request carries the signed-in user's token.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from mcp import types
from mcp.server import Server, ServerRequestContext

from common.logging import get_logger
from common.principal import AuthError
from common.user_tokens import TokenService
from finguard import messages
from finguard.audit import Actor
from finguard.gateway import EventSink, Gateway
from finguard.identity import (
    REQUEST_ID_HEADER,
    SESSION_ID_HEADER,
    GatewayIdentity,
    bearer_token,
)

log = get_logger(__name__)

SERVER_NAME = "finguard-gateway"


@dataclass(frozen=True)
class Caller:
    identity: GatewayIdentity
    sink: EventSink | None = None


# Returns the caller, or None when the request carries no valid identity.
IdentityResolver = Callable[[ServerRequestContext[Any, Any]], Caller | None]


def bound(identity: GatewayIdentity, sink: EventSink | None = None) -> IdentityResolver:
    caller = Caller(identity, sink)
    return lambda _ctx: caller


def from_token(tokens: TokenService) -> IdentityResolver:
    def resolve(ctx: ServerRequestContext[Any, Any]) -> Caller | None:
        headers = getattr(ctx.request, "headers", None)
        token = bearer_token(headers)
        if token is None or headers is None:
            return None
        try:
            user = tokens.verify(token)
        except AuthError:
            return None
        request_id, session_id = (
            (headers.get(h) or "")[:64] or None for h in (REQUEST_ID_HEADER, SESSION_ID_HEADER)
        )
        return Caller(
            GatewayIdentity(user.username, user.role, user.customer_id, request_id, session_id)
        )

    return resolve


def create_proxy_server(gateway: Gateway, resolve: IdentityResolver) -> Server[Any]:
    async def on_list_tools(
        ctx: ServerRequestContext[Any, Any], params: types.PaginatedRequestParams | None
    ) -> types.ListToolsResult:
        caller = resolve(ctx)
        if caller is None:
            gateway.audit.append(
                "tools.listed", decision="block", control_id="D1", detail={"reason": "no identity"}
            )
            return types.ListToolsResult(tools=[])
        tools = await gateway.list_tools(caller.identity, caller.sink)
        return types.ListToolsResult(tools=tools)

    async def on_call_tool(
        ctx: ServerRequestContext[Any, Any], params: types.CallToolRequestParams
    ) -> types.CallToolResult:
        caller = resolve(ctx)
        if caller is None:
            gateway.audit.append(
                "tool.blocked",
                decision="block",
                control_id="D1",
                actor=Actor("anonymous", "none"),
                tool=params.name,
                detail={"reason": "no verified identity"},
            )
            return types.CallToolResult(
                content=[types.TextContent(type="text", text=messages.UNAUTHENTICATED)],
                is_error=True,
            )
        outcome = await gateway.call_tool(
            caller.identity, params.name, dict(params.arguments or {}), caller.sink
        )
        return outcome.to_result()

    return Server(
        SERVER_NAME,
        title="FinGuard security gateway",
        instructions="Northwind Community Bank tools, mediated by the FinGuard gateway.",
        on_list_tools=on_list_tools,
        on_call_tool=on_call_tool,
    )
