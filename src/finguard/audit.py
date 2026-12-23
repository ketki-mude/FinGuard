"""D9: append-only, hash-chained JSONL audit log.

Every record carries `prev_hash` (the previous record's `hash`) and its own `hash`, the
SHA-256 of its canonical JSON without the `hash` field. Editing, deleting, inserting or
reordering any record breaks the chain at that point, which `verify` reports.

Writers in several processes (the API and the MCP proxy) can share one file: each append
takes an exclusive `flock`, re-reads the tail to find the current head, then writes.
Strings in `detail` are DLP-masked before they are hashed, so the log never holds a raw
PAN or SSN.

Truncating the newest records cannot be detected from the file alone; record the head
hash that `verify` prints somewhere else (a ticket, another system) to anchor it.

    uv run python -m finguard.audit verify [PATH] [--check-pii]
"""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import sys
import threading
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from finguard.dlp import ALL_MASK, Dlp

GENESIS_HASH = "sha256:" + "0" * 64
Decision = Literal["allow", "block", "hold", "redact", "neutralize", "filter", "quarantine", "info"]


@dataclass(frozen=True)
class Actor:
    username: str
    role: str
    customer_id: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {"username": self.username, "role": self.role, "customer_id": self.customer_id}


def canonical(record: dict[str, Any]) -> bytes:
    body = {k: v for k, v in record.items() if k != "hash"}
    return json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def record_hash(record: dict[str, Any]) -> str:
    return "sha256:" + hashlib.sha256(canonical(record)).hexdigest()


def _lines_backwards(fh: Any) -> Iterator[bytes]:
    """Non-empty complete lines of a binary file, last one first."""
    fh.seek(0, os.SEEK_END)
    pos, rest = fh.tell(), b""
    while pos > 0:
        step = min(8192, pos)
        pos -= step
        fh.seek(pos)
        lines = (fh.read(step) + rest).split(b"\n")
        rest = lines[0]  # may be the tail of a longer line: finish it with the next block
        yield from (line for line in reversed(lines[1:]) if line)
    if rest:
        yield rest


class AuditLog:
    def __init__(
        self,
        path: Path,
        dlp: Dlp | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        fsync: bool = False,
    ) -> None:
        self.path = path
        self._dlp = dlp or Dlp()
        self._clock = clock
        self._fsync = fsync
        self._lock = threading.Lock()

    def append(
        self,
        event: str,
        *,
        decision: Decision = "info",
        control_id: str | None = None,
        actor: Actor | None = None,
        request_id: str | None = None,
        session_id: str | None = None,
        tool: str | None = None,
        detail: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        safe_detail, _ = self._dlp.redact_json(detail or {}, ALL_MASK)
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a+b") as fh:
                fcntl.flock(fh, fcntl.LOCK_EX)
                try:
                    last = next(_lines_backwards(fh), None)
                    if last is None:
                        seq, prev = 0, GENESIS_HASH
                    else:
                        head = json.loads(last)
                        seq, prev = int(head["seq"]) + 1, str(head["hash"])
                    record: dict[str, Any] = {
                        "seq": seq,
                        "ts": self._clock().isoformat(),
                        "event": event,
                        "decision": decision,
                        "control_id": control_id,
                        "actor": actor.as_dict() if actor else None,
                        "request_id": request_id,
                        "session_id": session_id,
                        "tool": tool,
                        "detail": safe_detail,
                        "prev_hash": prev,
                    }
                    record["hash"] = record_hash(record)
                    fh.seek(0, os.SEEK_END)
                    fh.write(json.dumps(record, ensure_ascii=False).encode() + b"\n")
                    fh.flush()
                    if self._fsync:
                        os.fsync(fh.fileno())
                finally:
                    fcntl.flock(fh, fcntl.LOCK_UN)
        return record

    def tail(self, limit: int, after: int = -1) -> list[dict[str, Any]]:
        """The newest `limit` records with seq > after, oldest first. Reads backwards from
        the end, so polling a long log stays cheap."""
        if not self.path.exists():
            return []
        found: list[dict[str, Any]] = []
        with self.path.open("rb") as fh:
            for line in _lines_backwards(fh):
                record: dict[str, Any] = json.loads(line)
                if len(found) >= limit or int(record["seq"]) <= after:
                    break
                found.append(record)
        return found[::-1]

    def records(self) -> Iterator[dict[str, Any]]:
        yield from read_records(self.path)


def read_records(path: Path) -> Iterator[dict[str, Any]]:
    if not path.exists():
        return
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                yield json.loads(line)


@dataclass(frozen=True)
class VerifyReport:
    ok: bool
    records: int
    head_hash: str
    error: str | None = None
    line: int | None = None
    pii_findings: int = 0

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "records": self.records,
            "head_hash": self.head_hash,
            "error": self.error,
            "line": self.line,
            "pii_findings": self.pii_findings,
        }


def verify(path: Path, check_pii: bool = False, dlp: Dlp | None = None) -> VerifyReport:
    """Walk the chain; report the first broken link (1-based line number)."""
    if not path.exists():
        return VerifyReport(False, 0, GENESIS_HASH, f"{path} does not exist")
    scanner = dlp or Dlp()
    prev, count, pii = GENESIS_HASH, 0, 0
    with path.open(encoding="utf-8") as fh:
        for lineno, line in enumerate(fh, start=1):
            if not line.strip():
                return VerifyReport(False, count, prev, "blank line in the log", lineno)
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                return VerifyReport(False, count, prev, "line is not valid JSON", lineno)
            if record.get("seq") != count:
                msg = f"sequence gap: expected seq {count}, found {record.get('seq')}"
                return VerifyReport(False, count, prev, msg, lineno)
            if record.get("prev_hash") != prev:
                return VerifyReport(False, count, prev, "prev_hash does not match", lineno)
            if record.get("hash") != record_hash(record):
                return VerifyReport(False, count, prev, "record hash does not match", lineno)
            if check_pii:
                scanned = {k: v for k, v in record.items() if k not in ("hash", "prev_hash")}
                body = json.dumps(scanned, ensure_ascii=False)
                pii += len(scanner.contains(body, {"PAN", "SSN"}))
            prev = record["hash"]
            count += 1
    if pii:
        return VerifyReport(False, count, prev, f"{pii} raw PAN/SSN value(s) found", None, pii)
    return VerifyReport(True, count, prev)


def main(argv: list[str] | None = None) -> int:
    from common.config import get_settings

    parser = argparse.ArgumentParser(prog="python -m finguard.audit")
    sub = parser.add_subparsers(dest="command", required=True)
    v = sub.add_parser("verify", help="check the hash chain (exit 1 if it is broken)")
    v.add_argument("path", nargs="?", type=Path, help="audit log (default AUDIT_LOG_PATH)")
    v.add_argument("--check-pii", action="store_true", help="also fail on raw PAN/SSN values")
    args = parser.parse_args(argv)
    path = args.path or get_settings().audit_log_path
    report = verify(path, check_pii=args.check_pii)
    sys.stdout.write(json.dumps({"path": str(path), **report.as_dict()}, indent=2) + "\n")
    return 0 if report.ok else 1


if __name__ == "__main__":
    sys.exit(main())
