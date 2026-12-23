"""Run the bank MCP server. With FINGUARD_ENABLED=true it accepts only tool calls that carry
a scoped token signed by FinGuard, checked with FINGUARD_PUBLIC_KEY_PATH.

uv run python -m bank_mcp                                   # stdio (default)
uv run python -m bank_mcp --transport streamable-http --port 8101
"""

from __future__ import annotations

import argparse
import os
import sys

from mcp.server.transport_security import TransportSecuritySettings

from bank_data.db import create_schema, customer_count, make_engine, make_session_factory
from bank_mcp.rag import PolicyIndex
from bank_mcp.server import BankMcpServer, create_server
from bank_mcp.service_api import service_routes
from common.config import ConfigError, Settings, get_settings
from common.keys import load_public_key
from common.logging import configure_logging, get_logger
from common.scoped_tokens import ToolTokenVerifier

log = get_logger(__name__)


def build_server(settings: Settings) -> BankMcpServer:
    verifier: ToolTokenVerifier | None = None
    if settings.finguard_enabled:
        verifier = ToolTokenVerifier(load_public_key(settings.finguard_public_key_path))
    engine = make_engine(settings.database_url)
    create_schema(engine)
    sessions = make_session_factory(engine)
    if customer_count(sessions) == 0:
        raise ConfigError("the database is empty: run `uv run python -m bank_data.seed --reset`")
    server = create_server(sessions, PolicyIndex.from_directory(settings.policies_dir), verifier)
    if verifier is not None:  # the baseline has no service API: nothing would use it
        for route in service_routes(sessions, verifier):
            server.custom_route(route.path, methods=["POST"])(route.endpoint)
    return server


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m bank_mcp")
    parser.add_argument("--transport", choices=("stdio", "streamable-http"), default="stdio")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8101)
    parser.add_argument(
        "--allowed-host",
        action="append",
        default=[],
        help="Host header to accept (repeatable), e.g. bank-mcp:8101 inside Docker. "
        "Without it, binding to 127.0.0.1 only accepts localhost.",
    )
    args = parser.parse_args()

    configure_logging()
    os.umask(0o077)  # SQLite journals hold bank data too
    settings = get_settings()
    try:
        server = build_server(settings)
    except ConfigError as exc:
        log.error("bank_mcp_config_error", extra={"error": str(exc)})
        return 2
    log.info(
        "bank_mcp_starting",
        extra={"transport": args.transport, "requires_scoped_tokens": settings.finguard_enabled},
    )
    if args.transport == "stdio":
        server.run("stdio")
    else:
        security = (
            TransportSecuritySettings(allowed_hosts=args.allowed_host, allowed_origins=[])
            if args.allowed_host
            else None
        )
        server.run("streamable-http", host=args.host, port=args.port, transport_security=security)
    return 0


if __name__ == "__main__":
    sys.exit(main())
