"""Password check against the bank's user table."""

from __future__ import annotations

import secrets
from functools import cache

from bank_data.db import SessionFactory
from bank_data.models import User
from common.passwords import hash_password, verify_password
from common.principal import AuthError, Principal
from common.types import Role


@cache
def _dummy_hash() -> str:
    """Checked when the username is unknown, so timing doesn't reveal which users exist."""
    return hash_password(secrets.token_urlsafe(16))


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
