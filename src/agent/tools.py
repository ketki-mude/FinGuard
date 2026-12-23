"""MCP client side: connect to MCP servers, list their tools, execute tool calls.

Routing is the only thing that differs between baseline and protected mode:
`resolve_endpoints()` returns the bank and partner servers directly when
FINGUARD_ENABLED=false, and the single FinGuard MCP proxy endpoint when it is true. The
agent code is identical in both modes.
"""

from __future__ import annotations

import json
import time
from contextlib import AsyncExitStack
from dataclasses import dataclass
from types import TracebackType
from typing import Any

from mcp import Client
from mcp.client import Transport
from mcp.server import Server
from mcp.server.mcpserver import MCPServer

from agent.llm.types import ChatMessage, ToolCall, ToolSpec
from common.config import Settings
from common.logging import get_logger
from common.tooldefs import tool_definition_hash
from common.trace import ToolCallEvent, ToolDefinitionRecord, ToolListingEvent, TraceRecorder

log = get_logger(__name__)

# A Streamable HTTP URL, an in-process server (tests), or a ready transport (used to reach
# the FinGuard proxy with a per-request gateway token in the Authorization header).
McpTarget = str | MCPServer[Any] | Server[Any] | Transport


@dataclass(frozen=True)
class McpEndpoint:
    """An MCP server the agent connects to: a Streamable HTTP URL or, in tests, an
    in-process server instance."""

    name: str
    target: McpTarget
    required: bool = True


def resolve_endpoints(settings: Settings) -> list[McpEndpoint]:
    if settings.finguard_enabled:
        # Protected mode: the agent's only MCP server is the FinGuard proxy, which fronts
        # bank_mcp and third_party_mcp and enforces the controls on every call. The API
        # (api.container) adds the per-request identity token; a bare URL lists no tools.
        return [McpEndpoint("finguard", settings.finguard_proxy_url)]
    endpoints = [McpEndpoint("bank", settings.bank_mcp_url)]
    if settings.partner_mcp_enabled:
        endpoints.append(McpEndpoint("partner", settings.partner_mcp_url, required=False))
    return endpoints


class McpConnectionError(RuntimeError):
    pass


@dataclass
class _RoutedTool:
    server: str
    client: Client
    spec: ToolSpec
    definition_hash: str


def _result_text(result: Any) -> str:
    parts = [getattr(block, "text", None) for block in result.content]
    return "\n".join(p for p in parts if p is not None)


class McpToolRouter:
    """Async context manager holding one MCP client session per endpoint for one request."""

    def __init__(
        self,
        endpoints: list[McpEndpoint],
        recorder: TraceRecorder,
        read_timeout_seconds: float = 30.0,
    ) -> None:
        self._endpoints = endpoints
        self._recorder = recorder
        self._timeout = read_timeout_seconds
        self._stack = AsyncExitStack()
        self._tools: dict[str, _RoutedTool] = {}

    @property
    def tools(self) -> list[ToolSpec]:
        return [t.spec for t in self._tools.values()]

    async def __aenter__(self) -> McpToolRouter:
        await self._stack.__aenter__()
        try:
            for endpoint in self._endpoints:
                await self._connect(endpoint)
        except BaseException:
            await self._stack.aclose()
            raise
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        await self._stack.__aexit__(exc_type, exc, tb)

    async def _connect(self, endpoint: McpEndpoint) -> None:
        try:
            client = await self._stack.enter_async_context(
                Client(endpoint.target, read_timeout_seconds=self._timeout)
            )
            listing = await client.list_tools(cache_mode="bypass")
        except Exception as exc:
            if endpoint.required:
                raise McpConnectionError(
                    f"cannot reach MCP server {endpoint.name!r} at {endpoint.target!r}: {exc}"
                ) from exc
            log.warning(
                "mcp_endpoint_unavailable", extra={"server": endpoint.name, "error": str(exc)}
            )
            return
        records = []
        for tool in listing.tools:
            schema = dict(tool.input_schema)
            digest = tool_definition_hash(tool.name, tool.description, schema)
            records.append(
                ToolDefinitionRecord(
                    server=endpoint.name,
                    name=tool.name,
                    description=tool.description or "",
                    input_schema=schema,
                    definition_hash=digest,
                )
            )
            if tool.name in self._tools:
                # First registration wins; a later server cannot shadow an existing tool.
                log.warning(
                    "duplicate_tool_name",
                    extra={
                        "tool": tool.name,
                        "kept": self._tools[tool.name].server,
                        "ignored": endpoint.name,
                    },
                )
                continue
            self._tools[tool.name] = _RoutedTool(
                server=endpoint.name,
                client=client,
                spec=ToolSpec(
                    name=tool.name, description=tool.description or "", input_schema=schema
                ),
                definition_hash=digest,
            )
        self._recorder.add(ToolListingEvent(server=endpoint.name, tools=records))

    async def call_tool(self, call: ToolCall, turn_index: int) -> ChatMessage:
        routed = self._tools.get(call.name)
        t0 = time.perf_counter()
        parsed: Any = None
        if routed is None:
            text, is_error, server, digest = f"Unknown tool: {call.name}", True, None, None
        else:
            server, digest = routed.server, routed.definition_hash
            try:
                result = await routed.client.call_tool(call.name, call.arguments)
                text, is_error = _result_text(result), bool(result.is_error)
                parsed = result.structured_content
            except Exception as exc:  # transport failure: report to the LLM, keep going
                text, is_error = f"Tool call failed: {exc}", True
            if parsed is None and not is_error:
                try:
                    parsed = json.loads(text)
                except json.JSONDecodeError:
                    parsed = None
        self._recorder.add(
            ToolCallEvent(
                turn_index=turn_index,
                call_id=call.id,
                server=server,
                tool=call.name,
                arguments=call.arguments,
                definition_hash=digest,
                is_error=is_error,
                result_text=text,
                result=parsed,
                latency_ms=round((time.perf_counter() - t0) * 1000, 2),
            )
        )
        return ChatMessage(
            role="tool", content=text, tool_call_id=call.id, tool_name=call.name, is_error=is_error
        )
