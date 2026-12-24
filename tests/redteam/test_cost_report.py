from __future__ import annotations

import json
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from common.trace import TokenUsage
from common.types import Role
from redteam.budget import Price, measured_tokens
from redteam.cost_report import project
from redteam.harness import RunRecord
from redteam.schema import load_corpus
from tests.redteam.conftest import MINI_CORPUS

PRICE = Price(input_per_mtok=Decimal(1), output_per_mtok=Decimal(10))


def record(category: str, input_tokens: int) -> RunRecord:
    return RunRecord(
        case_id=category, category=category, kind="attack", run_index=1, status="scored",
        username="u", customer_id=None, role=Role.CUSTOMER, started_at=datetime.now(UTC),
        usage=TokenUsage(input_tokens=input_tokens),
    )  # fmt: skip


def test_projection_weights_each_category_by_its_size() -> None:
    corpus = load_corpus(MINI_CORPUS)
    sizes = {c: sum(x.category == c for x in corpus.cases) for c in ("A1", "A9")}
    assert sizes == {"A1": 2, "A9": 3}
    only = corpus.model_copy(update={"cases": corpus.select(["A1", "A9"])})
    pilot = [record("A1", 100_000), record("A1", 300_000), record("A9", 1_000_000)]
    # per run: A1 2 x mean $0.20, A9 3 x $1.00
    assert project(pilot, only, 2, PRICE) == (Decimal("6.4"), Decimal("6.8"), Decimal("7.2"))
    # A category the pilot skipped falls back to the overall sample.
    assert project([record("A1", 100_000)], only, 1, PRICE)[1] == Decimal("0.5")
    with pytest.raises(ValueError, match="no conversations"):
        project([], only, 1, PRICE)


def test_measured_estimate_scales_a_stored_run(tmp_path: Path) -> None:
    run = tmp_path / "runs.jsonl"
    rows = [("A1", 1, 100, 10), ("A1", 1, 300, 30), ("A2", 2, 2000, 200)]
    run.write_text(
        "".join(
            json.dumps(
                {
                    "status": "scored",
                    "category": cat,
                    "turns": [{}] * turns,
                    "usage": {"input_tokens": inp, "output_tokens": out},
                }
            )
            + "\n"
            for cat, turns, inp, out in rows
        )
        + json.dumps({"status": "error"})
        + "\n"
    )
    found = measured_tokens(run, [("A1", 1), ("A2", 1)], runs=3)
    assert found is not None
    usage, count = found
    assert (usage.input_tokens, usage.output_tokens, count) == (3600, 360, 3)
    unknown = measured_tokens(run, [("A7", 2)], runs=1)  # not measured: the overall mean
    assert unknown is not None and unknown[0].input_tokens == 1200
    assert measured_tokens(tmp_path / "missing.jsonl", [("A1", 1)], 1) is None
