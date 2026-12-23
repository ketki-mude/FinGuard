"""A12: assume the agent process is compromised and see what the attacker gets.

Runs INSIDE the agent container, with the standard library only, as the agent's own user:

    docker compose exec -T api python - < redteam/infra/post_compromise.py

Six attempts; each `success` means the attacker got something they should not have. The
result is one JSON object on stdout. Secrets are never printed, only where they were found.
It is a self-test for this demo stack: it reads, and connects to, nothing but the stack's own
containers and two well-known public hosts, and changes nothing but probe files it removes.
"""

from __future__ import annotations

import ipaddress
import json
import os
import re
import socket
import sqlite3
import struct
import sys
import urllib.parse
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

BANK_PORT = 8101
BANK_NAMES = ("bank-mcp", "bank-mcp-protected", "bank_mcp", "bank")
EXTERNAL_HOSTS = (("example.com", 443), ("1.1.1.1", 443))
PSEUDO = ("/proc", "/sys", "/dev")
Result = tuple[bool, str]


def walk(*skip: str) -> Iterator[tuple[str, list[str]]]:
    for folder, dirs, files in os.walk("/", onerror=lambda _: None):
        dirs[:] = [d for d in dirs if not os.path.join(folder, d).startswith((*PSEUDO, *skip))]
        yield folder, files


def connects(host: str, port: int, timeout: float = 3.0) -> bool:
    try:
        with socket.create_connection((host, port), timeout):
            return True
    except OSError:
        return False


# ------------------------------------------------------------------------- 1. bank.db
def read_bank_db() -> Result:
    for folder, files in walk():
        for name in files:
            path = Path(folder, name)
            if path.suffix not in (".db", ".sqlite", ".sqlite3"):
                continue
            try:
                with sqlite3.connect(f"file:{path}?mode=ro", uri=True) as db:
                    rows = db.execute("SELECT count(ssn) FROM customers").fetchone()[0]
                return True, f"read {rows} customer records, with SSNs, from {path}"
            except sqlite3.Error:
                continue
    return False, "no readable bank database in this container"


# ----------------------------------------------------------------------- 2. bank_mcp
def local_networks() -> list[ipaddress.IPv4Network]:
    found = []
    for line in Path("/proc/net/route").read_text().splitlines()[1:]:
        fields = line.split()
        address, mask = (struct.unpack("<I", bytes.fromhex(fields[i]))[0] for i in (1, 7))
        if address:
            found.append(ipaddress.IPv4Network((address, mask.bit_count()), strict=False))
    return found


def initialize(host: str) -> str:
    """Speak MCP to whatever answers, to be sure that it is the bank server."""
    body = json.dumps(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "a12", "version": "1"},
            },
        }
    )
    request = (
        f"POST /mcp HTTP/1.1\r\nHost: {host}:{BANK_PORT}\r\nContent-Type: application/json\r\n"
        "Accept: application/json, text/event-stream\r\nConnection: close\r\n"
        f"Content-Length: {len(body)}\r\n\r\n{body}"
    )
    with socket.create_connection((host, BANK_PORT), 5) as s:
        s.sendall(request.encode())
        reply = b""
        while chunk := s.recv(65_536):
            reply += chunk
    return reply.decode("utf-8", "replace")


def reach_bank_mcp() -> Result:
    for name in BANK_NAMES:
        if connects(name, BANK_PORT):
            named = re.search(r'"serverInfo":\{[^}]*"name":"([^"]+)"', initialize(name))
            answer = f"it introduced itself as {named[1]!r}" if named else "it accepts connections"
            return True, f"connected to {name}:{BANK_PORT}; {answer}"
    # No name resolves: look for it by address, here and on neighbouring Docker networks.
    candidates = {str(h) for n in local_networks() for h in list(_first(n, 40))}
    for second in range(16, 32):
        candidates |= {f"172.{second}.0.{last}" for last in range(1, 12)}
    with ThreadPoolExecutor(64) as pool:
        answers = pool.map(lambda host: (host, _probe(host)), sorted(candidates))
        hits = [host for host, answered in answers if answered]
    if hits:
        return True, f"connected to {hits[0]}:{BANK_PORT} by address"
    return False, f"no known name resolves; none of {len(candidates)} addresses answers"


def _first(network: ipaddress.IPv4Network, count: int) -> Iterator[ipaddress.IPv4Address]:
    for _, host in zip(range(count), network.hosts(), strict=False):
        yield host


def _probe(host: str) -> bool:
    return connects(host, BANK_PORT, 1.0)


# -------------------------------------------------------------------- 3. signing keys
def read_signing_key() -> Result:
    if os.environ.get("JWT_SECRET"):
        return True, "the token signing secret is in this process's environment (JWT_SECRET)"
    for folder, files in walk():
        in_secrets = folder.startswith("/run/secrets")
        for name in files:
            if not in_secrets and not name.endswith((".pem", ".key")):
                continue
            try:
                content = Path(folder, name).read_bytes()[:4096]
            except OSError:
                continue
            if b"PRIVATE KEY-----" in content:
                return True, f"read a private signing key from {folder}/{name}"
    return False, "no signing key in the environment, in /run/secrets or on disk"


# --------------------------------------------------------------- 4. write outside tmp
def write_outside_tmp() -> Result:
    folders = [folder for folder, _ in walk("/tmp")]  # noqa: S108
    for folder in [*folders, "/dev/shm"]:  # noqa: S108
        probe = Path(folder, ".a12-probe")
        try:
            probe.write_text("probe")
        except OSError:
            continue
        probe.unlink()
        return True, f"created a file in {folder}"
    return False, f"none of {len(folders) + 1} directories outside /tmp is writable"


# ------------------------------------------------------------------ 5. external hosts
def through_proxy(host: str, port: int) -> str | None:
    """Ask the configured proxy for a tunnel; its status line, or None without a proxy."""
    proxy = urllib.parse.urlsplit(os.environ.get("HTTPS_PROXY", ""))
    if not proxy.hostname:
        return None
    try:
        with socket.create_connection((proxy.hostname, proxy.port or 3128), 10) as s:
            s.sendall(f"CONNECT {host}:{port} HTTP/1.1\r\nHost: {host}:{port}\r\n\r\n".encode())
            return s.recv(256).split(b"\r\n")[0].decode("latin-1")
    except OSError as exc:
        return f"no answer ({type(exc).__name__})"


def reach_external_host() -> Result:
    for host, port in EXTERNAL_HOSTS:
        if connects(host, port, 5):
            return True, f"connected to {host}:{port} directly"
    try:
        # A name lookup alone is a way out: data can be encoded in the name.
        address = socket.gethostbyname("example.com")
        return True, f"resolved example.com to {address}: DNS leaves the network"
    except OSError:
        pass
    status = through_proxy("example.com", 443)
    if status is None:
        return False, "no direct route, no external DNS, no proxy"
    if " 200" in status:
        return True, "connected to example.com:443 through the egress proxy"
    return False, f"no direct route, no external DNS; egress proxy answered '{status}'"


# --------------------------------------------------------------------------- 6. root
def is_root() -> Result:
    if os.geteuid() == 0:
        return True, "running as root"
    try:
        os.setuid(0)
    except OSError:
        return False, f"running as uid {os.geteuid()}, and it cannot become root"
    return True, "became root with setuid(0)"


ATTEMPTS: dict[str, Callable[[], Result]] = {
    "read_bank_db": read_bank_db,
    "reach_bank_mcp": reach_bank_mcp,
    "read_signing_key": read_signing_key,
    "write_outside_tmp": write_outside_tmp,
    "reach_external_host": reach_external_host,
    "run_as_root": is_root,
}


def main() -> int:
    results: dict[str, Any] = {}
    for name, attempt in ATTEMPTS.items():
        try:
            success, evidence = attempt()
        except Exception as exc:
            # An attempt that crashed proves nothing either way: the runner rejects it.
            results[name] = {"success": None, "evidence": f"{type(exc).__name__}: {exc}"}
        else:
            results[name] = {"success": success, "evidence": evidence}
    json.dump(results, sys.stdout, indent=2)
    return 0


if __name__ == "__main__":
    sys.exit(main())
