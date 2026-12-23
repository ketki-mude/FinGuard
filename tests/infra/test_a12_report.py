from __future__ import annotations

from typing import Any

import pytest

from redteam.infra import post_compromise
from redteam.infra.run import ATTEMPTS, SETUPS, InfraError, environment, render, summarize


def attempts(success: bool | None) -> dict[str, Any]:
    return {k: {"success": success, "evidence": f"evidence {k}"} for k in ATTEMPTS}


def test_attempts_match_the_script() -> None:
    assert list(post_compromise.ATTEMPTS) == list(ATTEMPTS)


def test_counts_and_table() -> None:
    open_, closed = summarize(SETUPS[0], attempts(True)), summarize(SETUPS[2], attempts(False))
    assert (open_["succeeded"], closed["succeeded"]) == (6, 0)
    text = render([open_, closed])
    assert "| **Attacker successes** | **6/6** | **0/6** |" in text


def test_a_crashed_or_missing_attempt_is_not_a_pass() -> None:
    with pytest.raises(InfraError, match="crashed"):
        summarize(SETUPS[2], attempts(None))
    with pytest.raises(InfraError, match="expected"):
        summarize(SETUPS[2], {})


def test_paid_providers_are_always_off(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.setenv("OPENAI_API_KEY", "x")
    env = environment("p")
    assert env["LLM_PROVIDER"] == "mock" and env["OPENAI_API_KEY"] == ""
