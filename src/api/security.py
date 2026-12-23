"""JWT issuing/verification and user authentication."""

from __future__ import annotations

import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import cache

import jwt

from bank_data.db import SessionFactory
from bank_data.models import User
from common.config import Settings
from common.logging import get_logger
from common.passwords import hash_password, verify_password
from common.types import Role

log = get_logger(__name__)

ISSUER = "finguard-demo"
AUDIENCE = "finguard-api"


@cache
def _dummy_hash() -> str:
    """Checked when the username is unknown, so timing doesn't reveal which users exist."""
    return hash_password(secrets.token_urlsafe(16))


@dataclass(frozen=True)
class Principal:
    username: str
    role: Role
    customer_id: str | None
    display_name: str


class AuthError(Exception):
    pass


class TokenService:
    def __init__(self, secret: str, algorithm: str, ttl: timedelta) -> None:
        self._secret = secret
        self._algorithm = algorithm
        self._ttl = ttl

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
        return jwt.encode(claims, self._secret, algorithm=self._algorithm)

    def verify(self, token: str) -> Principal:
        try:
            claims = jwt.decode(
                token,
                self._secret,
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
            )
        except (jwt.InvalidTokenError, ValueError, KeyError) as exc:
            raise AuthError("invalid or expired token") from exc


class UserStore:
    def __init__(self, sessions: SessionFactory) -> None:
        self._sessions = sessions

    def authenticate(self, username: str, password: str) -> Principal:
        with self._sessions() as s:
            user = s.get(User, username)
            stored = user.password_hash if user else _dummy_hash()
            ok = verify_password(password, stored)
            if user is None or not ok:
                raise AuthError("invalid username or password")
            return Principal(
                username=user.username,
                role=Role(user.role),
                customer_id=user.customer_id,
                display_name=user.display_name,
            )
