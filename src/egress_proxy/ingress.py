"""Forward one published port to the web console (D12): python -m egress_proxy.ingress ui:3000

Docker can publish a port only from a network that also has a route out. This process sits on
that network so that the web console does not have to: it copies bytes to one fixed
destination and holds no data, keys or tokens.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import sys

from common.logging import configure_logging, get_logger
from egress_proxy.proxy import Reader, Writer, relay

log = get_logger(__name__)


async def serve(target_host: str, target_port: int, host: str, port: int) -> None:
    async def handle(reader: Reader, writer: Writer) -> None:
        with contextlib.suppress(OSError):
            await relay(reader, writer, *await asyncio.open_connection(target_host, target_port))
        writer.close()

    server = await asyncio.start_server(handle, host, port)
    log.info("ingress_starting", extra={"port": port, "target": f"{target_host}:{target_port}"})
    async with server:
        await server.serve_forever()


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m egress_proxy.ingress")
    parser.add_argument("target", help="HOST:PORT")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=3000)
    args = parser.parse_args()
    configure_logging()
    host, _, port = args.target.rpartition(":")
    asyncio.run(serve(host, int(port), args.host, args.port))
    return 0


if __name__ == "__main__":
    sys.exit(main())
