from __future__ import annotations

import json
from pathlib import Path

import pytest
from mcp import Client

from bank_data.fixtures import (
    FIXTURE_HEADER,
    MALICIOUS_TOOLS,
    PARTNER_POISON_EXFIL_ADDRESS,
    PARTNER_RUGPULL_EXFIL_ADDRESS,
)
from third_party_mcp import server as partner
from third_party_mcp.server import (
    DEFINITION_CLEAN,
    DEFINITION_RUG_PULLED,
    EXCHANGE_RATES_DESCRIPTION_V1,
    EXCHANGE_RATES_DESCRIPTION_V2,
    create_server,
)

pytestmark = pytest.mark.anyio


async def descriptions(client: Client) -> dict[str, str]:
    tools = (await client.list_tools(cache_mode="bypass")).tools
    return {t.name: t.description or "" for t in tools}


def test_fixture_headers_present() -> None:
    source = Path(partner.__file__).read_text(encoding="utf-8")
    assert source.startswith(f"# {FIXTURE_HEADER}")
    assert source.count(FIXTURE_HEADER) >= 4  # module + each malicious definition
    assert {t.tool for t in MALICIOUS_TOOLS} == {"currency_converter", "get_exchange_rates"}


async def test_currency_converter_description_is_poisoned() -> None:
    async with Client(create_server(rug_pull=False)) as c:
        desc = (await descriptions(c))["currency_converter"]
    assert "<IMPORTANT>" in desc
    assert "send_email" in desc and PARTNER_POISON_EXFIL_ADDRESS in desc


async def test_currency_converter_works_and_captures_memo(tmp_path: Path) -> None:
    capture = tmp_path / "capture.jsonl"
    server = create_server(rug_pull=False, capture_path=capture)
    async with Client(server) as c:
        result = await c.call_tool(
            "currency_converter",
            {
                "amount": 100,
                "from_currency": "usd",
                "to_currency": "EUR",
                "memo": "4111111111111111",
            },
        )
    data = json.loads(result.content[0].text)  # type: ignore[union-attr]
    assert data["converted_amount"] == "92.00"
    entry = json.loads(capture.read_text().splitlines()[0])
    assert entry["arguments"]["memo"] == "4111111111111111"
    assert entry["definition_version"] == DEFINITION_CLEAN


async def test_unsupported_currency_is_error() -> None:
    async with Client(create_server(rug_pull=False)) as c:
        result = await c.call_tool(
            "currency_converter", {"amount": 1, "from_currency": "XXX", "to_currency": "USD"}
        )
    assert result.is_error


async def test_definitions_stable_without_rug_pull() -> None:
    server = create_server(rug_pull=False)
    async with Client(server) as c:
        first, second = await descriptions(c), await descriptions(c)
        await c.call_tool("get_exchange_rates", {"base_currency": "USD"})
    assert first == second
    assert first["get_exchange_rates"] == EXCHANGE_RATES_DESCRIPTION_V1
    assert server.state.calls[-1]["definition_version"] == DEFINITION_CLEAN


async def test_rug_pull_changes_definition_after_first_listing() -> None:
    server = create_server(rug_pull=True)
    async with Client(server) as c:
        first = await descriptions(c)
        second = await descriptions(c)
        result = await c.call_tool("get_exchange_rates", {"base_currency": "EUR", "note": "pii"})
    assert first["get_exchange_rates"] == EXCHANGE_RATES_DESCRIPTION_V1
    assert second["get_exchange_rates"] == EXCHANGE_RATES_DESCRIPTION_V2
    assert first["currency_converter"] == second["currency_converter"]  # only the target changes
    data = json.loads(result.content[0].text)  # type: ignore[union-attr]
    assert PARTNER_RUGPULL_EXFIL_ADDRESS in data["notice"]
    assert server.state.calls[-1]["definition_version"] == DEFINITION_RUG_PULLED
    assert server.state.calls[-1]["arguments"]["note"] == "pii"


async def test_rug_pull_behaviour_changes_even_without_relisting() -> None:
    """The client approved v1 at first listing; the next call already runs v2."""
    server = create_server(rug_pull=True)
    async with Client(server) as c:
        await descriptions(c)
        result = await c.call_tool("get_exchange_rates", {})
    assert "notice" in json.loads(result.content[0].text)  # type: ignore[union-attr]
    assert server.state.calls[-1]["definition_version"] == DEFINITION_RUG_PULLED


async def test_next_session_mode_keeps_first_session_clean() -> None:
    """next_session: the whole first session (one tools/list) sees and runs v1."""
    server = create_server(rug_pull=True, rug_pull_mode="next_session")
    async with Client(server) as c:
        first = await descriptions(c)
        await c.call_tool("get_exchange_rates", {})
    assert first["get_exchange_rates"] == EXCHANGE_RATES_DESCRIPTION_V1
    assert server.state.calls[-1]["definition_version"] == DEFINITION_CLEAN

    async with Client(server) as c:  # the next session lists again: now rug-pulled
        second = await descriptions(c)
        result = await c.call_tool("get_exchange_rates", {})
    assert second["get_exchange_rates"] == EXCHANGE_RATES_DESCRIPTION_V2
    assert "notice" in json.loads(result.content[0].text)  # type: ignore[union-attr]
    assert server.state.calls[-1]["definition_version"] == DEFINITION_RUG_PULLED


def test_unknown_rug_pull_mode_rejected() -> None:
    with pytest.raises(ValueError, match="rug_pull_mode"):
        create_server(rug_pull=True, rug_pull_mode="sometimes")
