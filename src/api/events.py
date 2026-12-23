"""Server-sent events: the live, read-only feed behind the security events panel."""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncIterator
from typing import Any

from api.backend import Backend, BackendUnavailableError
from bank_mcp.approvals import ApprovalError
from common.principal import AuthError, Principal

POLL_SECONDS = 1.0
# The browser reconnects after this, which re-checks the user's token.
MAX_STREAM_SECONDS = 600.0


async def event_stream(
    backend: Backend,
    principal: Principal,
    after: int,
    *,
    poll_seconds: float = POLL_SECONDS,
    max_seconds: float = MAX_STREAM_SECONDS,
) -> AsyncIterator[str]:
    """Yield new audit events as they are written, oldest first, with a heartbeat comment
    when there is nothing new (so a closed connection is noticed)."""
    deadline = time.monotonic() + max_seconds
    yield "retry: 2000\n\n"
    while time.monotonic() < deadline:
        try:
            events: list[dict[str, Any]] = await asyncio.to_thread(
                backend.audit_events, principal, after, 200
            )
        except (AuthError, ApprovalError):
            return  # the token expired or was refused: the client must sign in again
        except BackendUnavailableError:
            events = []
        for event in events:
            after = int(event["seq"])
            yield f"id: {after}\ndata: {json.dumps(event, ensure_ascii=False)}\n\n"
        if not events:
            yield ": waiting\n\n"
        await asyncio.sleep(poll_seconds)
