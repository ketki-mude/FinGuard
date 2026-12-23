"""Run the egress proxy: python -m egress_proxy [--host 0.0.0.0] [--port 3128]

EGRESS_ALLOWLIST        HTTPS destinations, e.g. "api.openai.com:443"
EGRESS_LOCAL_ALLOWLIST  plain-HTTP destinations on the developer's machine (default: none)
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys

from common.logging import configure_logging, get_logger
from egress_proxy.proxy import MAX_HEADER_BYTES, EgressProxy, parse_destinations

log = get_logger(__name__)


async def serve(proxy: EgressProxy, host: str, port: int) -> None:
    server = await asyncio.start_server(proxy.handle, host, port, limit=MAX_HEADER_BYTES)
    log.info(
        "egress_proxy_starting",
        extra={
            "port": port,
            "allowed": sorted(f"{h}:{p}" for h, p in proxy.allowed),
            "local": sorted(f"{h}:{p}" for h, p in proxy.local),
        },
    )
    async with server:
        await server.serve_forever()


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m egress_proxy")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=3128)
    args = parser.parse_args()
    configure_logging()
    try:
        proxy = EgressProxy(
            allowed=parse_destinations(os.environ.get("EGRESS_ALLOWLIST", "")),
            local=parse_destinations(os.environ.get("EGRESS_LOCAL_ALLOWLIST", "")),
        )
    except ValueError as exc:
        log.error("egress_config_error", extra={"error": str(exc)})
        return 2
    asyncio.run(serve(proxy, args.host, args.port))
    return 0


if __name__ == "__main__":
    sys.exit(main())
