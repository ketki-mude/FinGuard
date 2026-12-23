"""Who is calling the gateway, and how the gateway knows it.

The identity comes from the user's verified JWT, never from the LLM. In-process (tests
and the red-team harness) the API binds it to the proxy instance directly. Over HTTP the
API sends a short-lived gateway token (a JWT with its own audience, signed with
JWT_SECRET) in the Authorization header; the proxy verifies it on every request.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import jwt

from common.types import Role
from finguard.audit import Actor

GATEWAY_ISSUER = "finguard-api"
GATEWAY_AUDIENCE = "finguard-gateway"
GATEWAY_TOKEN_TTL = timedelta(minutes=5)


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


class IdentityError(Exception):
    pass


class GatewayTokens:
    def __init__(self, secret: str, algorithm: str = "HS256", ttl: timedelta = GATEWAY_TOKEN_TTL):
        if not secret:
            raise ValueError("a gateway token secret is required")
        self._secret = secret
        self._algorithm = algorithm
        self._ttl = ttl

    def issue(self, identity: GatewayIdentity) -> str:
        now = datetime.now(UTC)
        claims = {
            "sub": identity.username,
            "role": identity.role.value,
            "cid": identity.customer_id,
            "rid": identity.request_id,
            "sid": identity.session_id,
            "iss": GATEWAY_ISSUER,
            "aud": GATEWAY_AUDIENCE,
            "iat": now,
            "exp": now + self._ttl,
            "jti": uuid.uuid4().hex,
        }
        return jwt.encode(claims, self._secret, algorithm=self._algorithm)

    def verify(self, token: str) -> GatewayIdentity:
        try:
            claims = jwt.decode(
                token,
                self._secret,
                algorithms=[self._algorithm],
                audience=GATEWAY_AUDIENCE,
                issuer=GATEWAY_ISSUER,
                options={"require": ["exp", "iat", "sub", "role"]},
            )
            return GatewayIdentity(
                username=claims["sub"],
                role=Role(claims["role"]),
                customer_id=claims.get("cid"),
                request_id=claims.get("rid"),
                session_id=claims.get("sid"),
            )
        except (jwt.InvalidTokenError, ValueError, KeyError) as exc:
            raise IdentityError("invalid or expired gateway token") from exc


def bearer_token(headers: object) -> str | None:
    """The bearer token from a headers mapping (Starlette or plain dict), if present."""
    get = getattr(headers, "get", None)
    if get is None:
        return None
    value = get("authorization") or get("Authorization")
    if not isinstance(value, str) or not value.lower().startswith("bearer "):
        return None
    return value[7:].strip() or None
