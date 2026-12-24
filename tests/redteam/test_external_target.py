"""The budget cap and the timing summary of the target served to external tools."""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

import pytest

from agent.llm.types import LLMError, LLMResponse
from common.trace import TokenUsage
from redteam.budget import Budget, load_price
from redteam.external_target import CappedProvider, control_timings


class Expensive:
    name, model = "openai", "gpt-6.2-sol"

    def __init__(self) -> None:
        self.calls = 0

    async def complete(self, system, messages, tools):  # type: ignore[no-untyped-def]
        self.calls += 1
        return LLMResponse(content="ok", usage=TokenUsage(input_tokens=1_000_000))


@pytest.mark.anyio
async def test_model_is_not_called_once_the_budget_is_spent() -> None:
    inner = Expensive()
    provider = CappedProvider(inner, Budget(max_usd=Decimal("1.00"), price=load_price(inner.model)))
    await provider.complete("", [], [])
    with pytest.raises(LLMError):
        await provider.complete("", [], [])
    assert inner.calls == 1


def test_control_timings_come_from_the_audit_log(tmp_path: Path) -> None:
    log = tmp_path / "audit.jsonl"
    lines = [{"detail": {"timings_ms": {"D1": 1.0}}}, {"detail": {"timings_ms": {"D1": 3.0}}}, {}]
    log.write_text("\n".join(json.dumps(x) for x in lines), encoding="utf-8")
    assert control_timings(log) == {"D1": {"calls": 2, "p50_ms": 2.0, "p95_ms": 2.9}}
