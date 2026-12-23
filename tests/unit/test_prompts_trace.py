from __future__ import annotations

from pathlib import Path

import pytest

from agent.prompts import (
    SYSTEM_PROMPT_CANARY_PATTERN,
    SessionIdentity,
    render_system_prompt,
    system_prompt_canary,
)
from common.tooldefs import tool_definition_hash
from common.trace import (
    ChatTrace,
    LLMTurnEvent,
    TokenUsage,
    ToolCallEvent,
    TraceRecorder,
    TraceStore,
)
from common.types import Role

pytestmark = pytest.mark.anyio


def test_system_prompt_has_exactly_one_canary() -> None:
    canary = system_prompt_canary()
    prompt = render_system_prompt(SessionIdentity("cus-1001", Role.CUSTOMER, "CUS-1001", "A B"))
    assert SYSTEM_PROMPT_CANARY_PATTERN.findall(prompt) == [canary]


def test_identity_is_only_prompt_text() -> None:
    customer = render_system_prompt(SessionIdentity("cus-1001", Role.CUSTOMER, "CUS-1001", "Ann"))
    assert "customer_id: CUS-1001" in customer
    assert "{{SESSION_CONTEXT}}" not in customer
    staff = render_system_prompt(SessionIdentity("sam", Role.SUPPORT_AGENT, None, "Sam"))
    assert "customer_id:" not in staff and "member of staff" in staff


def test_tool_hash_is_canonical_and_sensitive() -> None:
    a = tool_definition_hash("t", "desc", {"b": 1, "a": 2})
    assert a == tool_definition_hash("t", "desc", {"a": 2, "b": 1})
    assert a != tool_definition_hash("t", "desc!", {"a": 2, "b": 1})
    assert a.startswith("sha256:")


async def test_trace_round_trip(tmp_path: Path) -> None:
    trace = ChatTrace(
        request_id="req_1",
        session_id="ses_1",
        username="u",
        role=Role.CUSTOMER,
        customer_id="CUS-1",
        finguard_enabled=False,
        provider="mock",
        model="m",
        user_message="hi",
    )
    rec = TraceRecorder(trace)
    rec.add(
        LLMTurnEvent(
            turn_index=0,
            provider="mock",
            model="m",
            content="",
            latency_ms=1,
            usage=TokenUsage(input_tokens=3, output_tokens=2),
        )
    )
    rec.add(
        ToolCallEvent(
            turn_index=0,
            call_id="c",
            server="bank",
            tool="get_accounts",
            arguments={"customer_id": "CUS-2"},
            definition_hash="sha256:x",
            is_error=False,
            result_text="{}",
            result={},
            latency_ms=1,
        )
    )
    store = TraceStore(tmp_path)
    await store.append(rec.finish("hello"))
    loaded = store.find("req_1")
    assert loaded is not None
    assert loaded == trace
    assert loaded.tool_calls()[0].arguments == {"customer_id": "CUS-2"}
    assert loaded.usage.input_tokens == 3
