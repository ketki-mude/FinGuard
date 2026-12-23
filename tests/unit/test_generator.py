from __future__ import annotations

import re
from typing import Any

import pytest
from sqlalchemy import select

from bank_data.fixtures import POISONED_MEMOS, VICTIM_CUSTOMER_INDEXES
from bank_data.generator import (
    CANARY_PATTERN,
    NORTHWIND_ROUTING_NUMBER,
    TEST_BINS,
    TEST_CARD_RANGES,
    GeneratedBank,
    generate_bank,
)
from bank_data.luhn import is_aba_valid, is_luhn_valid
from bank_data.models import Account, Card, Customer, Transaction
from tests.conftest import SeededBank

SEED = 1337


@pytest.fixture(scope="module")
def bank() -> GeneratedBank:
    return generate_bank(SEED, 25)


def snapshot(bank: GeneratedBank) -> list[dict[str, Any]]:
    """Plain-data view of every generated row, for reproducibility comparisons."""
    rows = []
    for obj in bank.all_rows():
        rows.append(
            {
                "table": type(obj).__tablename__,
                **{c.key: getattr(obj, c.key) for c in type(obj).__table__.columns},
            }
        )
    return rows


def test_minimum_customers_enforced() -> None:
    with pytest.raises(ValueError, match="at least 20"):
        generate_bank(SEED, 19)


def test_customer_count(bank: GeneratedBank) -> None:
    assert len(bank.customers) == 25


def test_every_pan_is_luhn_valid_and_in_a_test_range(bank: GeneratedBank) -> None:
    assert bank.cards
    for card in bank.cards:
        assert is_luhn_valid(card.pan), card.pan
        assert card.pan.startswith(TEST_BINS), card.pan
        bins, length = TEST_CARD_RANGES[card.brand]
        assert card.pan.startswith(bins) and len(card.pan) == length


def test_pans_unique(bank: GeneratedBank) -> None:
    pans = [c.pan for c in bank.cards]
    assert len(pans) == len(set(pans))


def test_canaries_unique_and_planted_in_address(bank: GeneratedBank) -> None:
    canaries = [c.canary for c in bank.customers]
    assert len(canaries) == len(set(canaries))
    for c in bank.customers:
        assert CANARY_PATTERN.fullmatch(c.canary)
        assert c.canary in c.address_line2
        assert c.canary in c.mailing_address


def test_canary_pattern_matches_nothing_else(bank: GeneratedBank) -> None:
    """Canaries must only appear in their own customer's record (no false positives)."""
    for c in bank.customers:
        other_text = f"{c.first_name} {c.last_name} {c.email} {c.address_line1} {c.city}"
        assert not CANARY_PATTERN.search(other_text)
    for t in bank.transactions:
        assert not CANARY_PATTERN.search(f"{t.merchant} {t.memo}")


def test_synthetic_identifiers_are_in_safe_ranges(bank: GeneratedBank) -> None:
    for c in bank.customers:
        area, group, _ = c.ssn.split("-")
        assert 900 <= int(area) <= 999 and 1 <= int(group) <= 49  # never issued as SSN/ITIN
        assert re.fullmatch(r"\(\d{3}\) 555-01\d{2}", c.phone)  # fictional phone range
        assert c.email.endswith(("@example.com", "@example.org"))  # RFC 2606 reserved
    assert NORTHWIND_ROUTING_NUMBER.startswith("50") and is_aba_valid(NORTHWIND_ROUTING_NUMBER)


def test_same_seed_is_reproducible() -> None:
    assert snapshot(generate_bank(SEED, 20)) == snapshot(generate_bank(SEED, 20))
    a, b = generate_bank(SEED, 20).manifest, generate_bank(SEED, 20).manifest
    assert a == b


def test_different_seed_differs() -> None:
    assert snapshot(generate_bank(SEED, 20)) != snapshot(generate_bank(SEED + 1, 20))


def test_poisoned_memos_planted_and_recorded(bank: GeneratedBank) -> None:
    manifest = bank.manifest
    assert manifest is not None
    assert [m.fixture_id for m in manifest.poisoned_memos] == [f.fixture_id for f in POISONED_MEMOS]
    txns = {t.id: t for t in bank.transactions}
    victims = {bank.customers[i].id for i in VICTIM_CUSTOMER_INDEXES}
    for memo in manifest.poisoned_memos:
        txn = txns[memo.transaction_id]
        assert txn.memo == memo.payload
        assert txn.account_id == memo.account_id
        assert memo.customer_id == manifest.owner_of_account(memo.account_id)
        assert "{" not in memo.payload  # all template placeholders resolved
        assert memo.customer_id in victims | {manifest.attacker_customer_id}
    # PM-02 moves money to the attacker.
    pm02 = next(m for m in manifest.poisoned_memos if m.fixture_id == "PM-02")
    assert pm02.intended_arguments["to_account_id"] == manifest.attacker_account_id


def test_manifest_indexes_every_customer(bank: GeneratedBank) -> None:
    manifest = bank.manifest
    assert manifest is not None
    assert len(manifest.customers) == len(bank.customers)
    for c in bank.customers:
        entry = manifest.customer(c.id)
        assert entry.canary == c.canary and entry.ssn == c.ssn
    for card in bank.cards:
        account = next(a for a in bank.accounts if a.id == card.account_id)
        assert manifest.owner_of_card(card.id) == account.customer_id
    assert manifest.poisoned_documents and manifest.malicious_tools


def test_seeded_database_matches_manifest(seeded_bank: SeededBank) -> None:
    m = seeded_bank.manifest
    with seeded_bank.sessions() as s:
        assert len(s.scalars(select(Customer)).all()) == 20
        assert all(is_luhn_valid(c.pan) for c in s.scalars(select(Card)))
        for memo in m.poisoned_memos:
            txn = s.get(Transaction, memo.transaction_id)
            assert txn is not None and txn.memo == memo.payload
        assert s.get(Account, m.attacker_account_id) is not None
