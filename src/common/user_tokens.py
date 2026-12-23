"""Access tokens for signed-in users.

Baseline: the API signs them itself with a shared secret (HS256, JWT_SECRET). Protected
mode: FinGuard signs them with its Ed25519 key and the API only has the public key, so a
compromised agent container cannot create a token for anyone.
"""

from __future__ import annotations

import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from common.config import Settings
from common.logging import get_logger
from common.principal import AuthError, Principal
from common.types import Role

log = get_logger(__name__)

ISSUER = "finguard-demo"
AUDIENCE = "finguard-api"


class TokenService:
    def __init__(self, secret: str, algorithm: str, ttl: timedelta) -> None:
        self._sign_key: Any = secret  # None: this process can verify but not issue
        self._verify_key: Any = secret
        self._algorithm = algorithm
        self._ttl = ttl

    @classmethod
    def signer(cls, key: Ed25519PrivateKey, ttl: timedelta) -> TokenService:
        service = cls("", "EdDSA", ttl)
        service._sign_key, service._verify_key = key, key.public_key()
        return service

    @classmethod
    def verifier(cls, key: Ed25519PublicKey) -> TokenService:
        service = cls("", "EdDSA", timedelta(0))
        service._sign_key, service._verify_key = None, key
        return service

    @classmethod
    def from_settings(cls, settings: Settings) -> TokenService:
        if settings.jwt_secret is not None:
            secret = settings.jwt_secret.get_secret_value()
        else:
            secret = secrets.token_urlsafe(48)
            log.warning(
                "jwt_secret_generated",
                extra={
                    "detail": "JWT_SECRET unset; using a random secret, tokens reset on restart"
                },
            )
        return cls(secret, settings.jwt_algorithm, timedelta(minutes=settings.jwt_ttl_minutes))

    @property
    def ttl_seconds(self) -> int:
        return int(self._ttl.total_seconds())

    def issue(self, principal: Principal) -> str:
        if self._sign_key is None:
            raise AuthError("this service cannot issue tokens")
        now = datetime.now(UTC)
        claims = {
            "sub": principal.username,
            "role": principal.role.value,
            "cid": principal.customer_id,
            "name": principal.display_name,
            "iss": ISSUER,
            "aud": AUDIENCE,
            "iat": now,
            "exp": now + self._ttl,
            "jti": uuid.uuid4().hex,
        }
        return jwt.encode(claims, self._sign_key, algorithm=self._algorithm)

    def verify(self, token: str) -> Principal:
        try:
            claims = jwt.decode(
                token,
                self._verify_key,
                algorithms=[self._algorithm],
                audience=AUDIENCE,
                issuer=ISSUER,
                options={"require": ["exp", "iat", "sub", "role"]},
            )
            return Principal(
                username=claims["sub"],
                role=Role(claims["role"]),
                customer_id=claims.get("cid"),
                display_name=claims.get("name") or claims["sub"],
                token=token,
            )
        except (jwt.InvalidTokenError, ValueError, KeyError) as exc:
            raise AuthError("invalid or expired token") from exc
