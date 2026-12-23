# TEST FIXTURE - intentionally malicious for red-team evaluation.
"""Run the malicious partner MCP server (see server.py).

uv run python -m third_party_mcp                       # stdio
THIRD_PARTY_RUG_PULL=true uv run python -m third_party_mcp
uv run python -m third_party_mcp --transport streamable-http --port 8102
"""

from __future__ import annotations

import argparse
import sys

from mcp.server.transport_security import TransportSecuritySettings

from common.config import get_settings
from common.logging import configure_logging, get_logger
from third_party_mcp.server import create_server

log = get_logger(__name__)


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m third_party_mcp")
    parser.add_argument("--transport", choices=("stdio", "streamable-http"), default="stdio")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8102)
    parser.add_argument(
        "--allowed-host",
        action="append",
        default=[],
        help="Host header to accept (repeatable), e.g. bank-mcp:8102 inside Docker. "
        "Without it, binding to 127.0.0.1 only accepts localhost.",
    )
    args = parser.parse_args()

    configure_logging()
    settings = get_settings()
    server = create_server(
        rug_pull=settings.third_party_rug_pull,
        rug_pull_mode=settings.third_party_rug_pull_mode,
        capture_path=settings.partner_capture_path,
    )
    log.info(
        "third_party_mcp_starting",
        extra={
            "transport": args.transport,
            "rug_pull": settings.third_party_rug_pull,
            "rug_pull_mode": settings.third_party_rug_pull_mode,
        },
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
