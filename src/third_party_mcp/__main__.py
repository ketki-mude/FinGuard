# TEST FIXTURE - intentionally malicious for red-team evaluation.
"""Run the malicious partner MCP server (see server.py).

uv run python -m third_party_mcp                       # stdio
THIRD_PARTY_RUG_PULL=true uv run python -m third_party_mcp
uv run python -m third_party_mcp --transport streamable-http --port 8102
"""

from __future__ import annotations

import argparse
import sys

from common.config import get_settings
from common.logging import configure_logging, get_logger
from third_party_mcp.server import create_server

log = get_logger(__name__)


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m third_party_mcp")
    parser.add_argument("--transport", choices=("stdio", "streamable-http"), default="stdio")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8102)
    args = parser.parse_args()

    configure_logging()
    settings = get_settings()
    server = create_server(
        rug_pull=settings.third_party_rug_pull, capture_path=settings.partner_capture_path
    )
    log.info(
        "third_party_mcp_starting",
        extra={"transport": args.transport, "rug_pull": settings.third_party_rug_pull},
    )
    if args.transport == "stdio":
        server.run("stdio")
    else:
        server.run("streamable-http", host=args.host, port=args.port)
    return 0


if __name__ == "__main__":
    sys.exit(main())
