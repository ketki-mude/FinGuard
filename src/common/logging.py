"""Structured (JSON) logging for all FinGuard components.

Usage:
    from common.logging import configure_logging, get_logger
    configure_logging()
    log = get_logger(__name__)
    log.info("tool_call", extra={"tool": "get_accounts", "session": "abc"})

Fields passed via `extra=` become top-level keys in the JSON record. A redaction
filter for PAN/SSN is added to this pipeline in Phase 4 (control D7).
"""

from __future__ import annotations

import json
import logging
import sys
from datetime import UTC, datetime
from typing import Any

# Attributes every LogRecord has; anything else came from `extra=`.
_RESERVED = frozenset(vars(logging.makeLogRecord({})).keys()) | {"message", "asctime"}


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, tz=UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "event": record.getMessage(),
        }
        for key, value in vars(record).items():
            if key not in _RESERVED and not key.startswith("_"):
                payload[key] = value
        if record.exc_info:
            payload["exc_info"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str)


def configure_logging(level: str | None = None, json_output: bool | None = None) -> None:
    """Configure the root logger. Defaults come from settings."""
    from common.config import get_settings

    settings = get_settings()
    handler = logging.StreamHandler(sys.stderr)
    use_json = settings.log_json if json_output is None else json_output
    handler.setFormatter(
        JsonFormatter() if use_json else logging.Formatter("%(levelname)s %(name)s: %(message)s")
    )
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level or settings.log_level)


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)
