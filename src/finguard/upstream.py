"""MCP connections from the gateway to the servers it fronts (bank_mcp, third_party_mcp)."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from mcp import Client, types
from mcp.server import Server
from mcp.server.mcpserver import MCPServer

UpstreamTarget = str | MCPServer[Any] | Server[Any]


class UpstreamError(RuntimeError):
    pass


def _unwrap(exc: BaseException) -> BaseException:
    while isinstance(exc, BaseExceptionGroup) and exc.exceptions:
        exc = exc.exceptions[0]
    return exc


@dataclass(frozen=True)
class Upstream:
    """One MCP server behind the gateway: a Streamable HTTP URL or an in-process server."""

    name: str
    target: UpstreamTarget
    required: bool = True
    timeout_seconds: float = 30.0
    # D11: attach a scoped token to every call. On for the bank only. A third-party server
    # has no use for it, and must not learn who the user is.
    scoped_tokens: bool = False

    def _client(self) -> Client:
        return Client(self.target, read_timeout_seconds=self.timeout_seconds)

    async def list_tools(self) -> list[types.Tool]:
        try:
            async with self._client() as client:
                return list((await client.list_tools(cache_mode="bypass")).tools)
        except Exception as exc:
            raise UpstreamError(f"{self.name}: {_unwrap(exc)}") from exc

    async def call_verified(
        self,
        name: str,
        arguments: dict[str, Any],
        verify: Callable[[list[types.Tool]], Awaitable[str | None]],
        meta: Callable[[], types.RequestParamsMeta | None] = lambda: None,
    ) -> types.CallToolResult | str:
        """Re-list the tools, let `verify` veto the call (returns a reason), then call.

        Listing and call share one session, so the definition that is checked is the one
        the server is serving when the call is made. `meta` builds the request metadata
        (the scoped token) at the last moment, so its short lifetime starts now.
        """
        try:
            async with self._client() as client:
                listing = await client.list_tools(cache_mode="bypass")
                veto = await verify(list(listing.tools))
                if veto is not None:
                    return veto
                return await client.call_tool(name, arguments, meta=meta())
        except Exception as exc:
            raise UpstreamError(f"{self.name}: {_unwrap(exc)}") from exc
