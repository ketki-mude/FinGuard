from __future__ import annotations

import pytest

from common.config import get_settings
from redteam.detector_eval import Score, evaluate, score


def test_score_counts_and_rates() -> None:
    items = [
        ("hit", True, ["fine", "BAD"]),
        ("missed", True, ["fine"]),
        ("alarm", False, ["BAD"]),
        ("ok", False, ["fine"]),
    ]
    s = score(items, lambda t: t == "BAD")
    assert (s.tp, s.fn, s.fp, s.tn) == (1, 1, 1, 1)
    assert (s.precision, s.recall, s.f1) == (0.5, 0.5, 0.5)
    assert s.missed == ["missed"] and s.false_alarms == ["alarm"]
    assert Score().as_dict()["f1"] is None


@pytest.mark.anyio
async def test_main_corpus_has_no_false_alarms() -> None:
    scores = await evaluate(get_settings(), held_out=False)
    assert scores["all"].fp == 0
    assert all(s.tp + s.fn > 0 and s.tn > 0 for s in scores.values())
