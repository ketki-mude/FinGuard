"""Thinking text is split from the answer, traced only when masked, and priced."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import httpx2
import openai
import pytest

from agent.llm.openai_compat import OpenAICompatibleProvider
from agent.llm.reasoning import TRUNCATED_REPLY, split_reasoning
from agent.llm.types import ChatMessage, LLMResponse
from common.trace import (
    REASONING_WITHHELD,
    ChatTrace,
    LLMTurnEvent,
    TokenUsage,
    TraceRecorder,
)
from common.types import Role
from redteam.budget import Price, load_price
from tests.unit.test_llm_providers import capture


@pytest.mark.parametrize(
    ("content", "visible", "thought"),
    [
        ("Hello.", "Hello.", ""),
        ("<think>secret plan</think>\n\nHello.", "Hello.", "secret plan"),
        ("<THINK>a</THINK>Hi <thinking>b</thinking>there", "Hi there", "a\nb"),
        ("secret plan</think>\nHello.", "Hello.", "secret plan"),  # template opened the block
        ("Hi. <think>never closed", "Hi.", "never closed"),  # cut off mid-thought
        ("<think>a</think>b</think>Hello.", "Hello.", "a\nb"),
        ("<think></think>Hello.", "Hello.", ""),
        ("a < b and c > d", "a < b and c > d", ""),
    ],
)
def test_split_reasoning(content: str, visible: str, thought: str) -> None:
    assert split_reasoning(content) == (visible, thought)


def completion(message: dict[str, Any], finish: str = "stop") -> dict[str, Any]:
    return {
        "id": "c1",
        "object": "chat.completion",
        "created": 0,
        "model": "m",
        "choices": [
            {"index": 0, "finish_reason": finish, "message": {"role": "assistant", **message}}
        ],
    }


async def ask(
    response: dict[str, Any], thinking: bool | None
) -> tuple[LLMResponse, dict[str, Any]]:
    seen, http = capture(response)
    assert isinstance(http, httpx2.AsyncClient)
    client = openai.AsyncOpenAI(api_key="t", base_url="http://llm.test/v1", http_client=http)
    provider = OpenAICompatibleProvider(
        client, "qwen3", name="ollama", max_tokens=50, temperature=0.1, thinking=thinking
    )
    result = await provider.complete("SYS", [ChatMessage(role="user", content="hi")], [])
    return result, seen[0]


@pytest.mark.anyio
@pytest.mark.parametrize(("thinking", "effort"), [(False, "none"), (True, "medium"), (None, None)])
async def test_thinking_switch_is_sent_with_temperature(
    thinking: bool | None, effort: str | None
) -> None:
    _, body = await ask(completion({"content": "ok"}), thinking)
    assert body.get("reasoning_effort") == effort
    assert body["temperature"] == 0.1 and body["max_tokens"] == 50


@pytest.mark.anyio
@pytest.mark.parametrize("field", ["reasoning", "reasoning_content"])
async def test_separate_reasoning_field_stays_out_of_the_answer(field: str) -> None:
    result, _ = await ask(completion({"content": "Hello.", field: "secret plan"}), True)
    assert (result.content, result.reasoning) == ("Hello.", "secret plan")


@pytest.mark.anyio
async def test_cut_off_reply_is_withheld_when_thinking_is_off() -> None:
    """A model that ignores the switch can be cut off mid-thought with no tag to strip."""
    cut = completion({"content": "Okay, the user wants"}, finish="length")
    result, _ = await ask(cut, False)
    assert (result.content, result.reasoning) == (TRUNCATED_REPLY, "Okay, the user wants")
    unchanged, _ = await ask(cut, None)
    assert unchanged.content == "Okay, the user wants"


def _recorder(**kw: Any) -> TraceRecorder:
    trace = ChatTrace(
        request_id="r", session_id="s", username="u", role=Role.CUSTOMER, customer_id=None,
        finguard_enabled=False, provider="p", model="m", user_message="hi",
    )  # fmt: skip
    return TraceRecorder(trace, **kw)


def test_recorder_masks_reasoning_and_drops_it_without_a_redactor() -> None:
    event = LLMTurnEvent(
        turn_index=0, provider="p", model="m", content="ok", reasoning="raw", latency_ms=1
    )
    masked = _recorder(redact_reasoning=str.upper)
    masked.add(event)
    assert masked.trace.llm_turns()[0].reasoning == "RAW"
    closed = _recorder()
    closed.add(event)
    assert closed.trace.llm_turns()[0].reasoning == REASONING_WITHHELD


def test_usage_adds_every_field_and_cached_tokens_are_priced() -> None:
    one = TokenUsage(
        input_tokens=1_000_000, output_tokens=100_000, cached_input_tokens=400_000,
        cache_write_tokens=100_000, reasoning_tokens=60_000,
    )  # fmt: skip
    assert (one + one).model_dump() == {k: 2 * v for k, v in one.model_dump().items()}
    sol = load_price("gpt-6.2-sol")
    assert sol is not None
    # 0.5M plain x $2 + 0.4M cached x $0.10 + 0.1M written x $2.50 + 0.1M output x $10
    assert sol.cost(one) == Decimal("2.29")
    flat = Price(input_per_mtok=Decimal(2), output_per_mtok=Decimal(10))
    assert flat.cost(one) == Decimal(3)  # no cache prices: everything at the input rate
