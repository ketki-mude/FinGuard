"""Who is calling the gateway, and how the gateway knows it.

The identity comes from the user's verified token, never from the LLM. In-process (tests
and the red-team harness) the API binds it to the proxy instance directly. Over HTTP the
API forwards the signed-in user's own token, and FinGuard, which signed it at login,
verifies it on every request. The API has no key: it can pass on a token it was given, but
it cannot make one for somebody else.
"""

from __future__ import annotations

from dataclasses import dataclass

from common.types import Role
from finguard.audit import Actor

# Correlation ids for the audit log. Supplied by the API, so informational only.
REQUEST_ID_HEADER = "X-Request-Id"
SESSION_ID_HEADER = "X-Session-Id"


@dataclass(frozen=True)
class GatewayIdentity:
    username: str
    role: Role
    customer_id: str | None
    request_id: str | None = None
    session_id: str | None = None

    @property
    def actor(self) -> Actor:
        return Actor(self.username, self.role.value, self.customer_id)


def bearer_token(headers: object) -> str | None:
    """The bearer token from a headers mapping (Starlette or plain dict), if present."""
    get = getattr(headers, "get", None)
    if get is None:
        return None
    value = get("authorization") or get("Authorization")
    if not isinstance(value, str) or not value.lower().startswith("bearer "):
        return None
    return value[7:].strip() or None
