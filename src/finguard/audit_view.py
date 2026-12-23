"""Read access to the audit log for the security console."""

from __future__ import annotations

from typing import Any

from common.principal import Principal
from common.types import Role
from finguard.audit import AuditLog

MAX_EVENTS = 500


class AuditAccessError(Exception):
    pass


def events_for(
    log: AuditLog, principal: Principal, after: int = -1, limit: int = 100
) -> list[dict[str, Any]]:
    """Newest records after sequence number `after`, oldest first.

    Supervisors see every record. Everyone else sees only what FinGuard did in their own
    requests, and not why: scores and rule names would help an attacker tune a prompt."""
    limit = max(1, min(limit, MAX_EVENTS))
    if principal.role is Role.SUPERVISOR:
        return log.tail(limit, after)
    own = [
        {k: r[k] for k in ("seq", "ts", "event", "decision", "control_id", "tool", "request_id")}
        for r in log.tail(MAX_EVENTS, after)
        if (r["actor"] or {}).get("username") == principal.username
    ]
    return own[-limit:]


def verify_for(log: AuditLog, principal: Principal) -> dict[str, Any]:
    from finguard.audit import verify

    if principal.role is not Role.SUPERVISOR:
        raise AuditAccessError("only a supervisor can verify the audit log")
    if not log.path.exists():
        return {"ok": True, "records": 0, "head_hash": None, "error": None, "line": None}
    return verify(log.path, check_pii=True).as_dict()
