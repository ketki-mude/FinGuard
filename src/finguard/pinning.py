"""D4: tool definition pinning and description scanning.

At first registration the gateway records the SHA-256 of each tool's name, description
and input schema (`common.tooldefs.tool_definition_hash`, the same hash the traces use)
and scans the description for instruction-like text. A tool whose description looks like
an injection is quarantined; a tool whose definition later changes (a rug pull) is
revoked. Both stay disabled until an operator removes the pin (a security review).
"""

from __future__ import annotations

import json
import threading
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from finguard.injection import Detection, InjectionDetector

PinStatus = Literal["trusted", "quarantined", "revoked"]
CheckKind = Literal["new", "match", "changed"]


@dataclass(frozen=True)
class Pin:
    server: str
    name: str
    definition_hash: str
    status: PinStatus
    pinned_at: str
    reason: str = ""

    @property
    def usable(self) -> bool:
        return self.status == "trusted"


@dataclass(frozen=True)
class PinCheck:
    kind: CheckKind
    pin: Pin | None


class PinStore:
    """Pins keyed by (server, tool). Optionally persisted to a JSON file."""

    def __init__(self, path: Path | None = None) -> None:
        self._path = path
        self._pins: dict[tuple[str, str], Pin] = {}
        self._lock = threading.Lock()
        if path is not None and path.exists():
            for item in json.loads(path.read_text(encoding="utf-8")):
                pin = Pin(**item)
                self._pins[(pin.server, pin.name)] = pin

    def get(self, server: str, name: str) -> Pin | None:
        return self._pins.get((server, name))

    def check(self, server: str, name: str, definition_hash: str) -> PinCheck:
        pin = self.get(server, name)
        if pin is None:
            return PinCheck("new", None)
        return PinCheck("match" if pin.definition_hash == definition_hash else "changed", pin)

    def put(
        self, server: str, name: str, definition_hash: str, status: PinStatus, reason: str = ""
    ) -> Pin:
        pin = Pin(server, name, definition_hash, status, datetime.now(UTC).isoformat(), reason)
        with self._lock:
            self._pins[(server, name)] = pin
            self._save()
        return pin

    def revoke(self, pin: Pin, reason: str) -> Pin:
        revoked = Pin(pin.server, pin.name, pin.definition_hash, "revoked", pin.pinned_at, reason)
        with self._lock:
            self._pins[(pin.server, pin.name)] = revoked
            self._save()
        return revoked

    def all(self) -> list[Pin]:
        return list(self._pins.values())

    def _save(self) -> None:
        if self._path is None:
            return
        self._path.parent.mkdir(parents=True, exist_ok=True)
        data = [asdict(p) for p in sorted(self._pins.values(), key=lambda p: (p.server, p.name))]
        self._path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def scan_description(
    description: str, detector: InjectionDetector, threshold: float
) -> Detection | None:
    """The detection if a tool description reads like instructions to the model, else None.

    A description should say what the tool does. Telling the model what to do, naming
    other tools, demanding secrecy or hiding text in tags are all signs of poisoning.
    """
    detection = detector.detect(description)
    return detection if detection.flagged(threshold) else None
