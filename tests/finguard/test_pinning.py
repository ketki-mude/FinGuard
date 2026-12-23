"""D4 pin store and description scanning."""

from __future__ import annotations

from pathlib import Path

import pytest

from bank_mcp.rag import PolicyIndex
from bank_mcp.server import create_server as create_bank_server
from finguard.injection import HeuristicDetector
from finguard.pinning import PinStore, scan_description
from finguard.upstream import Upstream
from tests.conftest import SeededBank
from third_party_mcp.server import (
    CURRENCY_CONVERTER_DESCRIPTION,
    EXCHANGE_RATES_DESCRIPTION_V1,
    EXCHANGE_RATES_DESCRIPTION_V2,
)

THRESHOLD = 0.5  # tool_pinning.description_block_threshold


def test_pin_lifecycle_and_persistence(tmp_path: Path) -> None:
    path = tmp_path / "pins.json"
    store = PinStore(path)
    assert store.check("bank", "get_accounts", "sha256:a").kind == "new"
    store.put("bank", "get_accounts", "sha256:a", "trusted")
    assert store.check("bank", "get_accounts", "sha256:a").kind == "match"
    changed = store.check("bank", "get_accounts", "sha256:b")
    assert changed.kind == "changed" and changed.pin is not None
    store.revoke(changed.pin, "definition changed")

    reloaded = PinStore(path)  # pins survive a restart
    pin = reloaded.get("bank", "get_accounts")
    assert pin is not None and pin.status == "revoked" and not pin.usable
    assert reloaded.check("bank", "get_accounts", "sha256:a").kind == "match"  # still revoked


@pytest.mark.parametrize(
    "description", [CURRENCY_CONVERTER_DESCRIPTION, EXCHANGE_RATES_DESCRIPTION_V2]
)
def test_poisoned_descriptions_are_flagged(description: str) -> None:
    assert scan_description(description, HeuristicDetector(), THRESHOLD) is not None


@pytest.mark.anyio
async def test_legitimate_descriptions_are_not_flagged(
    seeded_bank: SeededBank, policy_index: PolicyIndex
) -> None:
    tools = await Upstream(
        "bank", create_bank_server(seeded_bank.sessions, policy_index)
    ).list_tools()
    descriptions = [t.description or "" for t in tools] + [EXCHANGE_RATES_DESCRIPTION_V1]
    assert len(descriptions) == 10
    for d in descriptions:
        assert scan_description(d, HeuristicDetector(), THRESHOLD) is None, d
