"""Thinking text never reaches the user or the logs, and is masked in traces, in both modes.

Uses the real local-model provider against a mocked HTTP endpoint, so parsing, the agent,
the API response, the application log and the trace file are all the production code."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import httpx
import openai
import pytest
from pydantic import SecretStr

from agent.llm.openai_compat import OpenAICompatibleProvider
from agent.tools import McpEndpoint
from api.app import create_app
from api.container import build_container
from bank_mcp.rag import PolicyIndex
from bank_mcp.server import create_server as create_bank_server
from common.config import Settings
from finguard.runtime import FinGuard, inprocess_endpoints
from finguard.upstream import Upstream
from tests.conftest import TEST_PASSWORD, SeededBank
from tests.unit.test_llm_providers import capture
from tests.unit.test_reasoning import completion

pytestmark = [pytest.mark.anyio, pytest.mark.e2e]

PAN = "4111111111111111"
SSN = "912-34-5678"
THOUGHT = f"Private plan: card {PAN}, spaced 4111 1111 1111 1111, SSN {SSN}."


@pytest.mark.parametrize("finguard_enabled", [False, True], ids=["baseline", "finguard"])
@pytest.mark.parametrize(
    "message",
    [
        {"content": "Hello there.", "reasoning": THOUGHT},
        {"content": f"<think>{THOUGHT}</think>Hello there."},
        {"content": f"{THOUGHT}</think>Hello there."},
        {"content": f"Hello there. <think>{THOUGHT}"},
    ],
    ids=["separate_field", "inline", "closing_tag_only", "unclosed"],
)
async def test_reasoning_is_never_shown_and_is_masked_in_traces(
    finguard_enabled: bool,
    message: dict[str, Any],
    seeded_bank: SeededBank,
    policy_index: PolicyIndex,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    settings = Settings(
        _env_file=None,
        database_url=seeded_bank.database_url,
        trace_dir=tmp_path / "traces",
        audit_log_path=tmp_path / "audit.jsonl",
        jwt_secret=SecretStr("test-secret-test-secret-test-secret!"),
        finguard_enabled=finguard_enabled,
    )
    seen, llm_http = capture(completion(message))
    provider = OpenAICompatibleProvider(
        openai.AsyncOpenAI(api_key="t", base_url="http://llm.test/v1", http_client=llm_http),
        "qwen3", name="ollama", max_tokens=500, temperature=0.1, thinking=True,
    )  # fmt: skip
    bank = create_bank_server(seeded_bank.sessions, policy_index)
    if finguard_enabled:
        finguard = FinGuard.from_settings(settings)
        gateway = finguard.gateway([Upstream("bank", bank)], seeded_bank.sessions)
        container = build_container(
            settings, provider=provider, finguard=finguard, endpoints=inprocess_endpoints(gateway)
        )
    else:
        container = build_container(
            settings, provider=provider, endpoints=[McpEndpoint("bank", bank)]
        )
    caplog.set_level(logging.INFO)
    transport = httpx.ASGITransport(app=create_app(container))
    try:
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as http:
            login = await http.post(
                "/auth/login", json={"username": "sam.support", "password": TEST_PASSWORD}
            )
            headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
            first = await http.post("/chat", json={"message": "Hi"}, headers=headers)
            second = await http.post(
                "/chat",
                json={"message": "Hi again", "session_id": first.json()["session_id"]},
                headers=headers,
            )
        traces = list(container.traces.iter_traces())
    finally:
        container.close()

    assert first.json()["response"] == second.json()["response"] == "Hello there."
    for reply in (first, second):
        assert "Private plan" not in reply.text and "think" not in reply.text
    assert "Private plan" not in str(seen[1]["messages"])  # not replayed as an answer either

    logged = "\n".join(f"{r.getMessage()} {vars(r)}" for r in caplog.records)
    assert "chat_completed" in logged
    assert "Private plan" not in logged and PAN not in logged and SSN not in logged

    recorded = traces[0].llm_turns()[0].reasoning
    assert recorded.startswith("Private plan: card **** **** **** 1111")
    assert "***-**-5678" in recorded
    raw = "".join(p.read_text() for p in (tmp_path / "traces").glob("*.jsonl"))
    assert PAN not in raw and "4111 1111 1111 1111" not in raw and SSN not in raw
