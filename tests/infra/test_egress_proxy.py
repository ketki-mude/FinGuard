from __future__ import annotations

import asyncio
import ssl
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import pytest

from egress_proxy.proxy import EgressProxy, parse_destinations, sni_host

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def client_hello(host: str | None) -> bytes:
    incoming, outgoing = ssl.MemoryBIO(), ssl.MemoryBIO()
    context = ssl.create_default_context()
    context.check_hostname = False
    tls = context.wrap_bio(incoming, outgoing, server_hostname=host)
    with pytest.raises(ssl.SSLWantReadError):
        tls.do_handshake()
    return outgoing.read()


@asynccontextmanager
async def serving(proxy: EgressProxy) -> AsyncIterator[tuple[int, int, list[bytes]]]:
    """The proxy plus an upstream that records what it gets and answers 'pong'."""
    seen: list[bytes] = []

    async def upstream(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        seen.append(await reader.read(65_536))
        writer.write(b"pong")
        await writer.drain()
        writer.close()

    up = await asyncio.start_server(upstream, "127.0.0.1", 0)
    up_port = up.sockets[0].getsockname()[1]
    proxy.allowed = frozenset({("localhost", up_port)}) if proxy.allowed else frozenset()
    proxy.local = frozenset({("localhost", up_port)}) if proxy.local else frozenset()
    front = await asyncio.start_server(proxy.handle, "127.0.0.1", 0)
    async with up, front:
        yield front.sockets[0].getsockname()[1], up_port, seen


async def exchange(port: int, first: bytes, second: bytes = b"") -> tuple[bytes, bytes]:
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    writer.write(first)
    head = await reader.readuntil(b"\r\n\r\n") if first.startswith(b"CONNECT") else b""
    if second:
        writer.write(second)
    rest = await asyncio.wait_for(reader.read(), 5)
    writer.close()
    return head, rest


ANY = frozenset({("x", 1)})


def test_destinations_are_exact_host_and_port() -> None:
    assert parse_destinations("API.openai.com:443, b.example:8443") == {
        ("api.openai.com", 443),
        ("b.example", 8443),
    }
    assert parse_destinations("") == frozenset()
    for bad in ("api.openai.com", "*.openai.com:443", ":443", "host:https"):
        with pytest.raises(ValueError, match="host:port"):
            parse_destinations(bad)


def test_sni_parsing() -> None:
    assert sni_host(client_hello("api.openai.com")) == "api.openai.com"
    assert sni_host(client_hello(None)) is None
    assert sni_host(b"GET / HTTP/1.1\r\n") is None
    assert sni_host(b"") is None


async def test_allowed_tunnel_relays_both_ways() -> None:
    async with serving(EgressProxy(ANY, allow_private=True)) as (port, up, seen):
        hello = client_hello("localhost")
        head, rest = await exchange(
            port, f"CONNECT localhost:{up} HTTP/1.1\r\n\r\n".encode(), hello
        )
        assert b"200" in head and rest == b"pong" and seen == [hello]


async def test_falls_back_to_the_next_address(monkeypatch: pytest.MonkeyPatch) -> None:
    async def resolve(self: EgressProxy, host: str, port: int) -> list[str]:
        return ["::1", "127.0.0.1"]  # nothing listens on ::1

    monkeypatch.setattr(EgressProxy, "_resolve", resolve)
    async with serving(EgressProxy(ANY)) as (port, up, _):
        connect = f"CONNECT localhost:{up} HTTP/1.1\r\n\r\n".encode()
        _, rest = await exchange(port, connect, client_hello("localhost"))
        assert rest == b"pong"


async def test_other_hosts_ports_and_methods_are_refused() -> None:
    async with serving(EgressProxy(ANY, allow_private=True)) as (port, up, seen):
        for request in (
            "CONNECT attacker.example:443",
            f"CONNECT localhost:{up + 1}",
            f"CONNECT localhost.attacker.example:{up}",
            f"CONNECT 127.0.0.1:{up}",
            "CONNECT nonsense",
        ):
            head, _ = await exchange(port, f"{request} HTTP/1.1\r\n\r\n".encode())
            assert b"403" in head, request
        # An HTTPS destination is not a plain-HTTP destination.
        _, reply = await exchange(port, f"GET http://localhost:{up}/ HTTP/1.1\r\n\r\n".encode())
        assert b"403" in reply
        assert seen == []


async def test_tls_server_name_must_match_the_tunnel() -> None:
    async with serving(EgressProxy(ANY, allow_private=True)) as (port, up, seen):
        connect = f"CONNECT localhost:{up} HTTP/1.1\r\n\r\n".encode()
        _, rest = await exchange(port, connect, client_hello("fronted.example"))
        assert b"pong" not in rest and seen == []


async def test_allowlisted_name_on_a_private_address_is_refused() -> None:
    async with serving(EgressProxy(ANY)) as (port, up, seen):
        head, _ = await exchange(port, f"CONNECT localhost:{up} HTTP/1.1\r\n\r\n".encode())
        assert b"403" in head and seen == []


async def test_local_http_forwarding_rewrites_the_request() -> None:
    async with serving(EgressProxy(frozenset(), local=ANY)) as (port, up, seen):
        request = (
            f"GET http://localhost:{up}/api/tags?x=1 HTTP/1.1\r\nHost: evil\r\n"
            "Proxy-Authorization: Basic abc\r\nAccept: */*\r\n\r\n"
        )
        _, reply = await exchange(port, request.encode())
        assert reply == b"pong"
        sent = seen[0].decode()
        assert sent.startswith("GET /api/tags?x=1 HTTP/1.1\r\n")
        assert f"Host: localhost:{up}" in sent and "evil" not in sent and "Proxy-" not in sent
