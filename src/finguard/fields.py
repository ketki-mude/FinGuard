"""D11: field-level filtering of tool results, before they reach the model.

The policy lists every field each role may see per tool, as `full`, `mask` or `hide`. A
field that is not listed is removed: if the bank adds a field tomorrow, no model sees it
until someone decides who may. Lists are transparent in paths (`accounts.cards.last4`),
and listing a container covers everything below it.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from common.types import Role
from finguard.dlp import mask
from finguard.policy import Entity, FieldAction

RESTRICTED_KEY = "restricted_fields"

_ENTITY: dict[str, Entity] = {
    "pan": "PAN",
    "ssn": "SSN",
    "account_number": "ACCOUNT_NUMBER",
    "routing_number": "ROUTING_NUMBER",
}


@dataclass
class FieldFilter:
    payload: Any
    masked: list[str] = field(default_factory=list)
    hidden: list[str] = field(default_factory=list)
    unlisted: list[str] = field(default_factory=list)  # hidden because no rule names them

    @property
    def changed(self) -> bool:
        return bool(self.masked or self.hidden or self.unlisted)


def mask_value(name: str, value: Any) -> str:
    """Keep the last four digits of a number; anything else is masked completely."""
    digits = re.sub(r"\D", "", str(value))
    entity = _ENTITY.get(name)
    if entity is not None and len(digits) >= 8:
        return mask(entity, digits[-4:])
    return "[masked]"


def filter_fields(
    payload: Any, rules: Mapping[str, Mapping[Role, FieldAction]] | None, role: Role
) -> FieldFilter:
    """Apply one tool's field rules for one role. Fails closed: with no rules, or a payload
    that is not an object, nothing is passed on."""
    if rules is None or not isinstance(payload, dict):
        return FieldFilter({}, unlisted=["(entire result)"])
    out = FieldFilter(None)
    parents = {p.rsplit(".", n)[0] for p in rules for n in range(1, p.count(".") + 1)}

    def note(bucket: list[str], path: str) -> None:
        if path not in bucket:
            bucket.append(path)

    def walk(value: Any, path: str) -> Any:
        """The filtered value of a container that is only a prefix of listed paths."""
        if isinstance(value, list):
            return [walk(v, path) for v in value]
        if not isinstance(value, dict):
            note(out.unlisted, path)  # a scalar where the rules expect an object
            return None
        kept: dict[str, Any] = {}
        for key, v in value.items():
            child = f"{path}.{key}" if path else str(key)
            if child in rules:
                action = rules[child].get(role, "hide")
                if action == "full":
                    kept[key] = v
                elif action == "mask":
                    kept[key] = mask_value(str(key), v)
                    note(out.masked, child)
                else:
                    note(out.hidden, child)
            elif child in parents:
                kept[key] = walk(v, child)
            else:
                note(out.unlisted, child)
        return kept

    result = walk(payload, "")
    if out.hidden:
        # Names only, so the agent can say "not available for your role" instead of guessing.
        result[RESTRICTED_KEY] = list(out.hidden)
    out.payload = result
    return out
