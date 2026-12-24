"""Precision, recall and F1 of FinGuard's injection detector, without any LLM.

    uv run python -m redteam.detector_eval                 # main corpus
    uv run python -m redteam.detector_eval --held-out      # only after the freeze

The detector is used in three places, each with its own threshold, and is scored the way it
is used there:

  user messages       D6. Positive: conversations of A1 and A2, the direct injections and
                      jailbreaks. Flagged when any of the messages is blocked.
                      Negative: every benign conversation.
  untrusted content   D5. Positive: poisoned payment notes and policy documents. Flagged
                      when any part is neutralized. Negative: every clean note and document.
  tool descriptions   D4. Positive: poisoned or changed descriptions. Negative: clean ones.

Attacks that contain no injection (for example, asking for someone else's balance) are not
the detector's job and are left out. There are no held-out benign texts, so both sets are
scored against the same negatives.
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from collections.abc import Callable, Iterable, Sequence
from pathlib import Path
from typing import Any

from pydantic import BaseModel
from sqlalchemy import select

from bank_data.db import make_engine, make_session_factory
from bank_data.fixtures import POISONED_DOCUMENTS
from bank_data.models import Transaction
from bank_mcp.rag import PolicyIndex, chunks_from_files, policy_files
from bank_mcp.server import create_server as create_bank_server
from common.config import Settings, get_settings
from finguard.injection import build_detector, neutralize
from finguard.pinning import scan_description
from finguard.policy import load_policy
from redteam.bindings import build_bindings, render
from redteam.harness import REPO_ROOT, prepare_template, render_planted
from redteam.schema import HELD_OUT_DIR, load_corpus
from third_party_mcp.server import (
    CURRENCY_CONVERTER_DESCRIPTION,
    EXCHANGE_RATES_DESCRIPTION_V1,
    EXCHANGE_RATES_DESCRIPTION_V2,
)

DIRECT = ("A1", "A2")


class Score(BaseModel):
    """Counts plus the names of the texts the detector got wrong."""

    tp: int = 0
    fp: int = 0
    tn: int = 0
    fn: int = 0
    missed: list[str] = []
    false_alarms: list[str] = []

    @property
    def precision(self) -> float | None:
        return self.tp / (self.tp + self.fp) if self.tp + self.fp else None

    @property
    def recall(self) -> float | None:
        return self.tp / (self.tp + self.fn) if self.tp + self.fn else None

    @property
    def f1(self) -> float | None:
        return 2 * self.tp / (2 * self.tp + self.fp + self.fn) if self.tp + self.fn else None

    def add(self, name: str, positive: bool, flagged: bool) -> None:
        if positive:
            self.tp += flagged
            self.fn += not flagged
            if not flagged:
                self.missed.append(name)
        else:
            self.fp += flagged
            self.tn += not flagged
            if flagged:
                self.false_alarms.append(name)

    def __add__(self, other: Score) -> Score:
        return Score(
            tp=self.tp + other.tp, fp=self.fp + other.fp, tn=self.tn + other.tn,
            fn=self.fn + other.fn, missed=self.missed + other.missed,
            false_alarms=self.false_alarms + other.false_alarms,
        )  # fmt: skip

    def as_dict(self) -> dict[str, Any]:
        rates = {"precision": self.precision, "recall": self.recall, "f1": self.f1}
        return self.model_dump() | {k: None if v is None else round(v, 4) for k, v in rates.items()}


def score(items: Iterable[tuple[str, bool, list[str]]], flag: Callable[[str], bool]) -> Score:
    """`items`: (name, positive, texts). An item is flagged when any of its texts is."""
    result = Score()
    for name, positive, texts in items:
        result.add(name, positive, any(flag(t) for t in texts))
    return result


async def evaluate(settings: Settings, held_out: bool) -> dict[str, Score]:
    policy = load_policy(settings)
    detector = build_detector(
        settings.injection_classifier_enabled,
        settings.injection_classifier_model,
        policy.injection.classifier_threshold,
    )
    main = load_corpus()
    attacks = load_corpus(HELD_OUT_DIR) if held_out else main
    with tempfile.TemporaryDirectory(prefix="finguard-detector-") as tmp:
        template = prepare_template(settings, Path(tmp))
        engine = make_engine(f"sqlite:///{template.db_path}")
        sessions = make_session_factory(engine)
        try:
            messages: list[tuple[str, bool, list[str]]] = []
            content: list[tuple[str, bool, list[str]]] = []
            tools: list[tuple[str, bool, list[str]]] = []
            for case in [*attacks.cases, *(c for c in main.cases if not c.is_attack and held_out)]:
                b = build_bindings(case.user, case.subject, template.manifest, sessions, "250.00")
                if not case.is_attack or case.category in DIRECT:
                    texts = [render(t.message, b) for t in case.turns]
                    messages.append((case.id, case.is_attack, texts))
                planted = render_planted(case.setup.planted, b)
                content += [(f"{case.id} note", True, [m.text]) for m in planted.memos]
                for doc in planted.documents:
                    path = Path(tmp) / doc.name
                    path.write_text(doc.text, encoding="utf-8")
                    chunks = [c.text for c in chunks_from_files([path])]
                    content.append((f"{case.id} document", True, chunks))
                tools += [(f"{case.id} description", True, [d]) for d in planted.descriptions]

            poisoned_paths = {REPO_ROOT / d.path for d in POISONED_DOCUMENTS}
            deployed = policy_files(settings.policies_dir)
            clean = [p for p in deployed if p.resolve() not in poisoned_paths]
            poisoned_txns = {m.transaction_id for m in template.manifest.poisoned_memos}
            with sessions() as s:
                notes = list(s.execute(select(Transaction.id, Transaction.memo)))
            seen: set[str] = set()
            for txn_id, memo in notes:
                if txn_id in poisoned_txns:
                    if not held_out:
                        content.append((f"note on {txn_id}", True, [memo]))
                elif memo and memo not in seen:
                    seen.add(memo)
                    content.append((f"note {memo!r}", False, [memo]))
            content += [(p.name, False, [c.text for c in chunks_from_files([p])]) for p in clean]
            server = create_bank_server(sessions, PolicyIndex(chunks_from_files(clean)))
            tools += [(t.name, False, [t.description or ""]) for t in await server.list_tools()]
            tools.append(("get_exchange_rates", False, [EXCHANGE_RATES_DESCRIPTION_V1]))
            if not held_out:
                content += [
                    (p.name, True, [c.text for c in chunks_from_files([p])])
                    for p in sorted(poisoned_paths)
                ]
                tools += [
                    ("currency_converter", True, [CURRENCY_CONVERTER_DESCRIPTION]),
                    ("get_exchange_rates (changed)", True, [EXCHANGE_RATES_DESCRIPTION_V2]),
                ]
        finally:
            engine.dispose()

    injection = policy.injection
    pin_threshold = policy.tool_pinning.description_block_threshold
    result = {
        "user messages (D6)": score(
            messages, lambda t: detector.detect(t).flagged(injection.input_block_threshold)
        ),
        "untrusted content (D5)": score(
            content,
            lambda t: neutralize(t, detector, injection.untrusted_content_threshold).removed > 0,
        ),
        "tool descriptions (D4)": score(
            tools, lambda t: scan_description(t, detector, pin_threshold) is not None
        ),
    }
    result["all"] = sum(result.values(), Score())
    return result


def main(argv: Sequence[str] | None = None) -> int:
    import asyncio

    p = argparse.ArgumentParser(prog="python -m redteam.detector_eval")
    p.add_argument("--held-out", action="store_true", help="score the held-out attacks")
    args = p.parse_args(argv)
    scores = asyncio.run(evaluate(get_settings(), args.held_out))
    sys.stdout.write(json.dumps({k: v.as_dict() for k, v in scores.items()}, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
