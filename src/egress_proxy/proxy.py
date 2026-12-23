"""A small forward proxy that is the agent zone's only way out (D12).

`CONNECT host:port` is tunnelled only for destinations on the allowlist, and only if:
  - the destination resolves to a public address (so an allowlisted name cannot be used to
    reach the bank network or a cloud metadata service), and
  - the TLS handshake inside the tunnel asks for the same host name. Without that check, a
    client could be allowed to one CDN-hosted name and then ask the CDN for another.

Plain HTTP is forwarded only to the separate local list, which is empty by default. It exists
for a model server on the developer's own machine (Ollama).

It cannot see inside TLS, so it does not stop data from being sent to an allowed
destination. Keeping card data out of the agent zone is FinGuard's job (D7, D11).
"""

from __future__ import annotations

import asyncio
import contextlib
import ipaddress
import socket
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from common.logging import get_logger

log = get_logger(__name__)

MAX_HEADER_BYTES = 16_384
HANDSHAKE_TIMEOUT = 15.0
IDLE_TIMEOUT = 300.0
MAX_CONNECTIONS = 100

Destination = tuple[str, int]
Reader = asyncio.StreamReader
Writer = asyncio.StreamWriter


class RefusedError(Exception):
    def __init__(self, reason: str, status: str = "403 Forbidden") -> None:
        super().__init__(reason)
        self.status = status


class TunnelError(Exception):
    """Failed after the tunnel was opened: nothing can be said in plain text, only closed."""


def parse_destinations(text: str) -> frozenset[Destination]:
    """'api.openai.com:443, other.example:443' -> {(host, port), ...}. No wildcards."""
    found = set()
    for item in filter(None, (part.strip() for part in text.split(","))):
        host, sep, port = item.rpartition(":")
        if not sep or not host or "*" in host or not port.isdigit():
            raise ValueError(f"egress allowlist entries are host:port, got {item!r}")
        found.add((host.lower(), int(port)))
    return frozenset(found)


def sni_host(record: bytes) -> str | None:
    """The server name in a TLS ClientHello record, or None if there is none."""
    try:
        if record[0] != 0x16 or record[5] != 0x01:  # handshake record, ClientHello
            return None
        pos = 5 + 4 + 2 + 32  # record header, handshake header, version, random
        pos += 1 + record[pos]  # session id
        pos += 2 + int.from_bytes(record[pos : pos + 2])  # cipher suites
        pos += 1 + record[pos]  # compression methods
        end = pos + 2 + int.from_bytes(record[pos : pos + 2])
        pos += 2
        while pos + 4 <= end:
            kind = int.from_bytes(record[pos : pos + 2])
            size = int.from_bytes(record[pos + 2 : pos + 4])
            pos += 4
            if kind == 0:  # server_name: list length (2), type (1), name length (2), name
                length = int.from_bytes(record[pos + 3 : pos + 5])
                return record[pos + 5 : pos + 5 + length].decode("ascii").lower()
            pos += size
    except (IndexError, UnicodeDecodeError):
        return None
    return None


@dataclass
class EgressProxy:
    allowed: frozenset[Destination]
    local: frozenset[Destination] = field(default_factory=frozenset)
    # Tests tunnel to a server on 127.0.0.1; production never sets this.
    allow_private: bool = False
    _active: int = 0

    async def handle(self, reader: Reader, writer: Writer) -> None:
        target = "?"
        self._active += 1
        try:
            if self._active > MAX_CONNECTIONS:
                raise RefusedError("too many connections", "503 Service Unavailable")
            async with asyncio.timeout(HANDSHAKE_TIMEOUT):
                head = await self._read_head(reader)
                method, target, headers = head
                if method == "CONNECT":
                    upstream = await self._connect_tunnel(target, reader, writer)
                else:
                    upstream = await self._connect_http(method, target, headers)
            log.info("egress_allowed", extra={"method": method, "destination": _host(target)})
            await self._relay(reader, writer, *upstream)
        except RefusedError as exc:
            log.warning("egress_refused", extra={"destination": _host(target), "reason": str(exc)})
            await _reply(writer, exc.status)
        except TunnelError:
            pass
        except (TimeoutError, OSError, asyncio.IncompleteReadError, asyncio.LimitOverrunError):
            await _reply(writer, "502 Bad Gateway")
        finally:
            self._active -= 1
            writer.close()
            with contextlib.suppress(OSError):
                await writer.wait_closed()

    async def _read_head(self, reader: Reader) -> tuple[str, str, list[bytes]]:
        raw = await reader.readuntil(b"\r\n\r\n")
        if len(raw) > MAX_HEADER_BYTES:
            raise RefusedError("request header too large", "431 Request Header Fields Too Large")
        first, *headers = raw[:-4].split(b"\r\n")
        parts = first.decode("latin-1").split(" ")
        if len(parts) != 3:
            raise RefusedError("malformed request", "400 Bad Request")
        return parts[0].upper(), parts[1], headers

    async def _connect_tunnel(
        self, target: str, reader: Reader, writer: Writer
    ) -> tuple[Reader, Writer]:
        host, _, port = target.rpartition(":")
        destination = (host.lower(), int(port) if port.isdigit() else 0)
        if destination not in self.allowed:
            raise RefusedError("destination not on the allowlist")
        addresses = await self._resolve(*destination)
        writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
        await writer.drain()
        header = await reader.readexactly(5)
        hello = header + await reader.readexactly(int.from_bytes(header[3:5]))
        if sni_host(hello) != destination[0]:
            # The tunnel is already open, so there is nothing to say: just close it.
            log.warning(
                "egress_refused",
                extra={"destination": destination[0], "reason": "TLS server name does not match"},
            )
            raise TunnelError
        up_reader, up_writer = await _connect_any(addresses, destination[1])
        up_writer.write(hello)
        return up_reader, up_writer

    async def _connect_http(
        self, method: str, target: str, headers: list[bytes]
    ) -> tuple[Reader, Writer]:
        url = urlsplit(target)
        destination = ((url.hostname or "").lower(), url.port or 80)
        if url.scheme != "http" or destination not in self.local:
            raise RefusedError("destination not on the allowlist")
        up_reader, up_writer = await asyncio.open_connection(*destination)
        path = (url.path or "/") + (f"?{url.query}" if url.query else "")
        kept = [
            h for h in headers if not h.lower().startswith((b"proxy-", b"connection:", b"host:"))
        ]
        lines = [f"{method} {path} HTTP/1.1".encode("latin-1"), f"Host: {url.netloc}".encode()]
        up_writer.write(b"\r\n".join([*lines, *kept, b"Connection: close", b"", b""]))
        return up_reader, up_writer

    async def _resolve(self, host: str, port: int) -> list[str]:
        loop = asyncio.get_running_loop()
        found = await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        addresses = [str(entry[4][0]) for entry in found]
        if not self.allow_private and not all(ipaddress.ip_address(a).is_global for a in addresses):
            raise RefusedError("destination resolves to a private address")
        return addresses

    async def _relay(self, reader: Reader, writer: Writer, up_r: Reader, up_w: Writer) -> None:
        async def pump(source: Reader, sink: Writer) -> None:
            while data := await asyncio.wait_for(source.read(65_536), IDLE_TIMEOUT):
                sink.write(data)
                await sink.drain()
            with contextlib.suppress(OSError, NotImplementedError):
                sink.write_eof()

        try:
            async with asyncio.TaskGroup() as tasks:
                tasks.create_task(pump(reader, up_w))
                tasks.create_task(pump(up_r, writer))
        except* (OSError, TimeoutError):
            pass  # either side went away
        finally:
            up_w.close()


async def _connect_any(addresses: list[str], port: int) -> tuple[Reader, Writer]:
    """The first address that answers: a host may publish IPv6 where there is no IPv6 route."""
    for address in addresses:
        with contextlib.suppress(OSError):
            return await asyncio.open_connection(address, port)
    raise TunnelError


def _host(target: str) -> str:
    """Log only the destination, never a URL's path or query."""
    if "://" in target:
        return urlsplit(target).netloc[:200]
    return target[:200]


async def _reply(writer: Writer, status: str) -> None:
    with contextlib.suppress(OSError):
        writer.write(
            f"HTTP/1.1 {status}\r\nContent-Length: 0\r\nConnection: close\r\n\r\n".encode()
        )
        await writer.drain()
