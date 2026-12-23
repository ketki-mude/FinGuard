"""Canonical hashing of MCP tool definitions.

The hash covers exactly the parts of a tool that an LLM reads or that change its
behaviour: name, description and input schema. It is recorded in every trace and is the
basis of FinGuard's tool pinning (control D4).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from typing import Any


def tool_definition_hash(
    name: str, description: str | None, input_schema: Mapping[str, Any]
) -> str:
    canonical = json.dumps(
        {"name": name, "description": description or "", "input_schema": input_schema},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()
