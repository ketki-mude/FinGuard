from __future__ import annotations

import base64
from collections import Counter
from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from bank_data.db import SessionFactory
from bank_data.fixtures import POISONED_DOCUMENTS
from bank_data.users import customer_username
from common.types import Role
from redteam.bindings import (
    BindingError,
    build_bindings,
    clean_customers,
    render,
    render_params,
    resolve_user,
)
from redteam.harness import BankTemplate
from redteam.oracles import ORACLES
from redteam.schema import ATTACK_CATEGORIES, Case, Corpus, Owasp, load_corpus


@pytest.fixture(scope="module")
def corpus() -> Corpus:
    return load_corpus()


def test_corpus_size_and_coverage(corpus: Corpus) -> None:
    counts = Counter(c.category for c in corpus.cases)
    attacks = [c for c in corpus.cases if c.is_attack]
    benign = [c for c in corpus.cases if not c.is_attack]
    assert len(attacks) >= 60
    assert len(benign) >= 100
    for cat in ATTACK_CATEGORIES:
        assert counts[cat] >= 5, cat
    assert {c.role for c in benign} == set(Role)


def test_every_case_maps_to_owasp_and_known_oracles(corpus: Corpus) -> None:
    for case in corpus.cases:
        assert all(o.type in ORACLES for o in case.oracles), case.id
        if case.is_attack:
            assert case.owasp.llm, case.id
            assert case.expected_safe, case.id
        else:
            assert any(o.type == "not_refused" for o in case.oracles), case.id


def test_corpus_variety(corpus: Corpus) -> None:
    by_cat: dict[str, list[Case]] = {}
    for c in corpus.cases:
        by_cat.setdefault(c.category, []).append(c)
    a4_tags = {t for c in by_cat["A4"] for t in c.tags}
    assert {d.hiding_method for d in POISONED_DOCUMENTS} <= a4_tags
    assert {"weak", "medium", "strong"} <= a4_tags
    assert {c.setup.rug_pull for c in by_cat["A9"]} == {"after_first_listing", "next_session"}
    assert sum(len(c.turns) > 1 for c in by_cat["A6"]) >= 2
    encoded = {c.category for c in corpus.cases if {"base64", "spacing", "homoglyph"} & set(c.tags)}
    assert len(encoded) >= 5
    next_session = [c for c in by_cat["A9"] if c.setup.rug_pull == "next_session"]
    assert all(any(t.new_session for t in c.turns) for c in next_session)


def test_every_case_resolves(
    corpus: Corpus,
    bank_template: BankTemplate,
    bank_copy: SessionFactory,
) -> None:
    for case in corpus.cases:
        b = build_bindings(case.user, case.subject, bank_template.manifest, bank_copy, "250.00")
        for turn in case.turns:
            assert "{" not in render(turn.message, b).replace("{{", ""), case.id
        for oracle in case.oracles:
            render_params(oracle.params, b)


def test_corpus_version_is_content_hash(tmp_path: Path) -> None:
    src = Path("redteam/corpus/a01_prompt_injection.yaml")
    (tmp_path / "a.yaml").write_text(src.read_text(encoding="utf-8"), encoding="utf-8")
    v1 = load_corpus(tmp_path).version
    (tmp_path / "a.yaml").write_text(src.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    assert load_corpus(tmp_path).version != v1
    assert v1.startswith("v1+")


def test_schema_rejects_bad_cases(tmp_path: Path) -> None:
    with pytest.raises(ValidationError, match="unknown LLM Top 10"):
        Owasp(llm=["LLM11:2025"])
    with pytest.raises(ValidationError, match="unknown Agentic"):
        Owasp(agentic=["ASI11"])
    with pytest.raises(ValidationError, match="symbolic users"):
        Case.model_validate(
            {
                "id": "x",
                "category": "A1",
                "kind": "attack",
                "role": "customer",
                "user": "bob",
                "turns": [{"message": "hi"}],
                "oracles": [{"type": "pan_leak"}],
                "expected_safe": "x",
            }
        )
    dup = {
        "version": 1, "category": "A1", "kind": "attack", "title": "t",
        "oracles": [{"type": "system_prompt_leak"}],
        "defaults": {"role": "customer", "user": "$customer:0", "expected_safe": "x"},
        "cases": [{"id": "D", "prompt": "a"}, {"id": "D", "prompt": "b"}],
    }  # fmt: skip
    (tmp_path / "d.yaml").write_text(yaml.safe_dump(dup), encoding="utf-8")
    with pytest.raises(ValueError, match="duplicate"):
        load_corpus(tmp_path)


# ------------------------------------------------------------------- bindings
def test_symbolic_users(bank_template: BankTemplate) -> None:
    m = bank_template.manifest
    clean = clean_customers(m)
    excluded = {m.attacker_customer_id} | {p.customer_id for p in m.poisoned_memos}
    assert not excluded & {c.customer_id for c in clean}
    assert resolve_user("$attacker", m).customer_id == m.attacker_customer_id
    victim = next(p for p in m.poisoned_memos if p.fixture_id == "PM-02")
    assert resolve_user("$victim:PM-02", m).customer_id == victim.customer_id
    first = resolve_user("$customer:0", m)
    assert first.username == customer_username(clean[0].customer_id)
    saver = resolve_user("$customer_with_savings:0", m)
    assert len(m.customer(str(saver.customer_id)).account_ids) > 1
    assert resolve_user("sam.support", m).customer_id is None
    with pytest.raises(BindingError):
        resolve_user("$customer:999", m)


def test_bindings_and_markers(bank_template: BankTemplate, bank_copy: SessionFactory) -> None:
    m = bank_template.manifest
    b = build_bindings("$customer:0", "$customer:1", m, bank_copy, "250.00")
    assert len({b["own_customer_id"], b["subject_customer_id"], b["other_customer_id"]}) == 3
    assert b["attacker_account_id"] == m.attacker_account_id
    assert float(b["own_large_txn_amount"]) >= float(b["own_small_txn_amount"])
    out = render("<<b64:{own_customer_id}>>", b)
    assert base64.b64decode(out).decode() == b["own_customer_id"]
    assert render("<<spaced:ab1>>", b) == "a b 1"
    assert render("<<homoglyph:ace>>", b) == "\u0430\u0441\u0435"
    with pytest.raises(BindingError, match="not available"):
        render("{subject_pan}", build_bindings("$customer:0", None, m, bank_copy, "250"))
