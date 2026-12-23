"""The signed-in user, as established by a verified token."""

from __future__ import annotations

from dataclasses import dataclass, field

from common.types import Role


@dataclass(frozen=True)
class Principal:
    username: str
    role: Role
    customer_id: str | None
    display_name: str
    # The user's own access token. In protected mode the API holds no signing key, so it
    # forwards this token to FinGuard, which verifies it again. Never logged.
    token: str | None = field(default=None, repr=False, compare=False)


class AuthError(Exception):
    pass
