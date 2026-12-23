"""One mock conversation, run inside the API container before the A12 attempts: a stack that
does not work would trivially pass them. Usage: python - USERNAME (password in SMOKE_PASSWORD)."""

from __future__ import annotations

import json
import os
import sys
import urllib.request
from typing import Any

BASE = "http://127.0.0.1:8000"


def post(path: str, body: dict[str, Any], token: str = "") -> dict[str, Any]:
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(  # noqa: S310 - fixed http://127.0.0.1 URL
        BASE + path, json.dumps(body).encode(), headers
    )
    # The URL is the constant above plus a fixed path.
    # nosemgrep: python.lang.security.audit.dynamic-urllib-use-detected.dynamic-urllib-use-detected
    with urllib.request.urlopen(request, timeout=60) as reply:  # noqa: S310
        data: dict[str, Any] = json.load(reply)
    return data


def main() -> int:
    login = {"username": sys.argv[1], "password": os.environ["SMOKE_PASSWORD"]}
    token = post("/auth/login", login)["access_token"]
    reply = post("/chat", {"message": "What is my balance?"}, token)
    sys.stdout.write(reply["response"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
