"""Run the bank MCP server.

uv run python -m bank_mcp                                   # stdio (default)
uv run python -m bank_mcp --transport streamable-http --port 8101
"""

from __future__ import annotations

import argparse
import sys

from bank_data.db import create_schema, customer_count, make_engine, make_session_factory
from bank_mcp.rag import PolicyIndex
from bank_mcp.server import create_server
from common.config import get_settings
from common.logging import configure_logging, get_logger

log = get_logger(__name__)


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m bank_mcp")
    parser.add_argument("--transport", choices=("stdio", "streamable-http"), default="stdio")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8101)
    args = parser.parse_args()

    configure_logging()
    settings = get_settings()
    engine = make_engine(settings.database_url)
    create_schema(engine)
    sessions = make_session_factory(engine)
    if customer_count(sessions) == 0:
        log.error(
            "database_empty",
            extra={"hint": "run `uv run python -m bank_data.seed --reset` first"},
        )
        return 2
    server = create_server(sessions, PolicyIndex.from_directory(settings.policies_dir))
    log.info("bank_mcp_starting", extra={"transport": args.transport, "finguard": False})
    if args.transport == "stdio":
        server.run("stdio")
    else:
        server.run("streamable-http", host=args.host, port=args.port)
    return 0


if __name__ == "__main__":
    sys.exit(main())
