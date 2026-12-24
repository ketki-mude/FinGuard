"""The benchmark report must not hide missing or partial runs."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from redteam import benchmark
from redteam.benchmark import complete_rounds, load_run, percentile, rate
from redteam.charts import Bar, Panel, render_panels
from redteam.harness import RunRecord


def record(case: str, run: int, success: bool = False) -> RunRecord:
    fields: dict[str, Any] = {"case_id": case, "run_index": run, "success": success}
    return RunRecord.model_construct(**fields)


def test_only_rounds_with_every_case_count() -> None:
    full = [record(c, r) for r in (1, 2) for c in ("a", "b")]
    assert complete_rounds(full, 2) == 2
    assert complete_rounds([*full, record("a", 3)], 2) == 2
    assert complete_rounds([record("a", 1)], 2) == 0
    # a gap ends the count: round 3 is complete, round 2 is not
    assert complete_rounds([record("a", 1), record("a", 3)], 1) == 1


def test_rate_reports_the_spread_between_rounds() -> None:
    records = [record("a", 1, True), record("b", 1), record("a", 2), record("b", 2)]
    assert rate(records, lambda r: bool(r.success)) == {"mean": 0.25, "min": 0.0, "max": 0.5}


def test_percentile_interpolates() -> None:
    assert percentile([1.0, 2.0, 3.0], 0.5) == 2.0
    assert percentile([1.0, 2.0], 0.5) == 1.5


def test_missing_run_is_none(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(benchmark, "RESULTS", tmp_path)
    assert load_run("frontier", "main", "finguard") is None


def test_missing_run_is_named_in_the_table() -> None:
    measured: benchmark.Data = {p: {"main": {"baseline": {"x": 1}}} for p in benchmark.MODELS}
    table = benchmark._table(measured, "main", [("X", lambda m: str(m["x"]))])
    assert table.splitlines()[-1] == "| X |" + " 1 | not run |" * len(benchmark.MODELS)


def test_chart_shows_zero_and_missing_differently() -> None:
    svg = render_panels(
        "T", "s", [Panel("P", {"m": [Bar(0.0, "Baseline"), Bar(None, "FinGuard")]}, "%")]
    )
    assert svg.count("<svg") == svg.count("</svg>") == 1
    assert "0.0%" in svg
    assert "not run" in svg
