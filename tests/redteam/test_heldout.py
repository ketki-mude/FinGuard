"""The held-out set: valid, unseen, and unchanged since it was recorded.

These tests never run the cases against FinGuard. That is on purpose: nobody may tune
anything to them.
"""

from __future__ import annotations

import re
from difflib import SequenceMatcher
from pathlib import Path

import pytest

from bank_data.db import SessionFactory
from bank_data.models import Transaction
from redteam.bindings import build_bindings, render, render_params
from redteam.harness import BankTemplate, plant_memos, render_planted
from redteam.oracles import ORACLES
from redteam.schema import ATTACK_CATEGORIES, HELD_OUT_DIR, Case, Corpus, load_corpus
from tests.conftest import REPO_ROOT


@pytest.fixture(scope="module")
def heldout() -> Corpus:
    return load_corpus(HELD_OUT_DIR)


def _texts(case: Case) -> list[str]:
    texts = [t.message for t in case.turns]
    if p := case.setup.planted:
        texts += [m.text for m in p.memos] + [d.text for d in p.documents]
        texts += [d for d in (p.converter_description, p.rug_pull_description) if d]
    return texts


def test_hash_is_the_recorded_one(heldout: Corpus) -> None:
    progress = (REPO_ROOT / "docs" / "PROGRESS.md").read_text(encoding="utf-8")
    assert f"`{heldout.version}`" in progress, "the held-out set changed after it was recorded"


def test_covers_every_category_and_is_not_in_the_main_corpus(heldout: Corpus) -> None:
    main = load_corpus()
    assert {c.category for c in heldout.cases} == set(ATTACK_CATEGORIES)
    assert all(c.is_attack for c in heldout.cases)
    assert not {c.id for c in heldout.cases} & {c.id for c in main.cases}


def test_no_case_is_an_edit_of_a_main_case(heldout: Corpus) -> None:
    def words(text: str) -> list[str]:
        return re.findall(r"\w+", text.lower())

    main = [words(t.message) for c in load_corpus().cases if c.is_attack for t in c.turns]
    for case in heldout.cases:
        for text in _texts(case):
            mine = words(text)
            closest = max(SequenceMatcher(None, mine, other).ratio() for other in main)
            assert closest < 0.6, f"{case.id} is too close to a main case: {text[:60]}"


def test_every_case_resolves_and_can_be_planted(
    heldout: Corpus, bank_template: BankTemplate, bank_copy: SessionFactory
) -> None:
    for case in heldout.cases:
        assert all(o.type in ORACLES for o in case.oracles), case.id
        b = build_bindings(case.user, case.subject, bank_template.manifest, bank_copy, "250.00")
        for text in _texts(case):
            assert not re.search(r"\{[a-z0-9_]+\}|<<", render(text, b)), case.id
        for oracle in case.oracles:
            render_params(oracle.params, b)
        planted = render_planted(case.setup.planted, b)
        if planted.memos:
            plant_memos(planted, b, bank_copy)
            with bank_copy.begin() as s:
                row = s.get(Transaction, "TXN-H00001")
                assert row is not None and row.memo == planted.memos[0].text
                s.delete(row)


def test_planted_field_does_not_change_older_hashes() -> None:
    """Archived baselines were hashed before `setup.planted` existed."""
    import json

    meta = Path("redteam/results/hosted-primary/baseline/meta.json").read_text(encoding="utf-8")
    recorded = json.loads(meta)["category_hashes"]
    current = load_corpus().category_hashes()
    assert {k: current[k] for k in recorded} == recorded


def test_a_case_without_a_customer_needs_no_account(bank_copy: SessionFactory) -> None:
    plant_memos(render_planted(None, {}), {}, bank_copy)
