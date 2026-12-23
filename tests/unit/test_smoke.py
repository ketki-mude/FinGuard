from __future__ import annotations

import importlib
import json
import logging

import pytest

from common.logging import JsonFormatter, TextFormatter

PACKAGES = [
    "agent",
    "api",
    "bank_data",
    "bank_mcp",
    "common",
    "finguard",
    "third_party_mcp",
]


@pytest.mark.parametrize("name", PACKAGES)
def test_package_importable(name: str) -> None:
    assert importlib.import_module(name).__doc__


def test_json_log_record_includes_extra_fields() -> None:
    record = logging.makeLogRecord(
        {"name": "t", "levelname": "INFO", "msg": "tool_call", "tool": "get_accounts"}
    )
    out = json.loads(JsonFormatter().format(record))
    assert out["event"] == "tool_call"
    assert out["tool"] == "get_accounts"
    assert out["level"] == "INFO"


def test_text_log_record_includes_extra_fields() -> None:
    record = logging.makeLogRecord(
        {"name": "t", "levelname": "ERROR", "msg": "seed_failed", "error": "already seeded"}
    )
    assert TextFormatter().format(record) == "ERROR t: seed_failed error=already seeded"
