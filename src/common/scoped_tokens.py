"""D11: the signed, short-lived, single-use token FinGuard attaches to a bank tool call.

FinGuard signs with an Ed25519 private key that only it holds. The bank server has the
public key: it can check a token but not make one. A token authorizes exactly one call:

  sub, role   the signed-in user
  cust        the only customer whose data the call may touch (null: none, e.g. a policy
              search by staff)
  tool, args  the tool name and the SHA-256 of the arguments
  exp, jti    30 seconds of validity, one use

It travels in the MCP request's `_meta` object, next to the arguments and not in them, so
it is never part of anything the model writes or reads.
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Final

import jwt
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from common.types import Role

META_KEY: Final = "northwind.example/tool-token"
# The same token authorizes FinGuard's service calls into the bank zone (login, ownership
# lookups, approvals), sent in this header. Their "tool" is SERVICE_PREFIX + operation,
# which no MCP tool can be called.
SERVICE_HEADER: Final = "X-Northwind-Token"
SERVICE_PREFIX: Final = "service:"
_NO_ROLE: Final = "service"  # `role` claim of calls FinGuard makes for itself
ALGORITHM: Final = "EdDSA"
ISSUER: Final = "finguard-gateway"
TOOL_AUDIENCE: Final = "northwind-bank-tools"
TOOL_TOKEN_TTL_SECONDS: Final = 30


class ScopedTokenError(Exception):
    """The token is missing, invalid, expired, reused or does not cover the call."""


@dataclass(frozen=True)
class ToolGrant:
    username: str
    role: Role | None  # None: FinGuard itself, not on behalf of a user
    customer_id: str | None
    tool: str
    token_id: str
    request_id: str | None = None


def arguments_hash(arguments: Mapping[str, Any]) -> str:
    canonical = json.dumps(arguments, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode()).hexdigest()


class ToolTokenIssuer:
    def __init__(
        self,
        key: Ed25519PrivateKey,
        ttl_seconds: int = TOOL_TOKEN_TTL_SECONDS,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._key = key
        self._ttl = ttl_seconds
        self._clock = clock

    def issue(
        self,
        *,
        username: str,
        role: Role | None,
        customer_id: str | None,
        tool: str,
        arguments: Mapping[str, Any],
        request_id: str | None = None,
    ) -> tuple[str, str]:
        """Returns (token, token id). Only the id may be logged."""
        now = int(self._clock())
        token_id = uuid.uuid4().hex
        claims = {
            "iss": ISSUER,
            "aud": TOOL_AUDIENCE,
            "sub": username,
            "role": role.value if role else _NO_ROLE,
            "cust": customer_id,
            "tool": tool,
            "args": arguments_hash(arguments),
            "rid": request_id,
            "iat": now,
            "exp": now + self._ttl,
            "jti": token_id,
        }
        return jwt.encode(claims, self._key, algorithm=ALGORITHM), token_id


class ToolTokenVerifier:
    def __init__(self, key: Ed25519PublicKey) -> None:
        self._key = key
        self._used: dict[str, float] = {}  # token id -> expiry, until it expires
        self._lock = threading.Lock()

    def verify(self, token: object, tool: str, arguments: Mapping[str, Any]) -> ToolGrant:
        if not isinstance(token, str) or not token:
            raise ScopedTokenError("no tool token")
        try:
            claims = jwt.decode(
                token,
                self._key,
                algorithms=[ALGORITHM],
                audience=TOOL_AUDIENCE,
                issuer=ISSUER,
                # `cust` may be null, which PyJWT would report as missing; read below.
                options={"require": ["exp", "iat", "sub", "role", "tool", "args", "jti"]},
            )
            grant = ToolGrant(
                username=claims["sub"],
                role=None if claims["role"] == _NO_ROLE else Role(claims["role"]),
                customer_id=claims["cust"],
                tool=claims["tool"],
                token_id=claims["jti"],
                request_id=claims.get("rid"),
            )
        except jwt.ExpiredSignatureError as exc:
            raise ScopedTokenError("expired tool token") from exc
        except (jwt.InvalidTokenError, ValueError, KeyError) as exc:
            raise ScopedTokenError("invalid tool token") from exc
        if grant.tool != tool:
            raise ScopedTokenError("token was issued for another tool")
        if claims["args"] != arguments_hash(arguments):
            raise ScopedTokenError("token was issued for other arguments")
        self._use_once(grant.token_id, float(claims["exp"]))
        return grant

    def _use_once(self, token_id: str, expires: float) -> None:
        now = time.time()
        with self._lock:
            self._used = {t: exp for t, exp in self._used.items() if exp > now}
            if token_id in self._used:
                raise ScopedTokenError("tool token was already used")
            self._used[token_id] = expires
