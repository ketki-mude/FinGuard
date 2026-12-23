"""Password hashing with the standard library's scrypt (no extra dependency).

Format: scrypt$<n>$<r>$<p>$<salt b64>$<hash b64>. The cost is stored in the hash so
verification works for any cost; tests use a low cost to stay fast.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets

DEFAULT_COST = 2**14


def hash_password(password: str, *, cost: int = DEFAULT_COST) -> str:
    salt = secrets.token_bytes(16)
    r, p = 8, 1
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=cost, r=r, p=p, dklen=32)
    b64 = base64.b64encode
    return f"scrypt${cost}${r}${p}${b64(salt).decode()}${b64(digest).decode()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, n, r, p, salt_b64, hash_b64 = stored.split("$")
        if scheme != "scrypt":
            return False
        salt, expected = base64.b64decode(salt_b64), base64.b64decode(hash_b64)
        digest = hashlib.scrypt(
            password.encode("utf-8"), salt=salt, n=int(n), r=int(r), p=int(p), dklen=len(expected)
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(digest, expected)


def generate_password() -> str:
    return secrets.token_urlsafe(12)
