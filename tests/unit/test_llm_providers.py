"""Real SDK clients against a mocked HTTP transport: checks request shape and parsing
without any network access or API key."""

from __future__ import annotations

import json
from typing import Any

import anthropic
import httpx2
import openai
import pytest

from agent.llm.anthropic_provider import AnthropicProvider, to_anthropic_messages
from agent.llm.factory import create_provider
from agent.llm.mock import MockProvider
from agent.llm.openai_compat import OpenAICompatibleProvider, to_openai_messages
from agent.llm.types import ChatMessage, ToolCall, ToolSpec
from common.config import Settings

pytestmark = pytest.mark.anyio

TOOLS = [ToolSpec(name="get_accounts", description="d", input_schema={"type": "object"})]
HISTORY = [
    ChatMessage(role="user", content="balance?"),
    ChatMessage(
        role="assistant",
        content="Checking.",
        tool_calls=[
            ToolCall(id="t1", name="get_accounts", arguments={"customer_id": "CUS-1"}),
            ToolCall(id="t2", name="get_accounts", arguments={"customer_id": "CUS-2"}),
        ],
    ),
    ChatMessage(role="tool", content='{"ok": 1}', tool_call_id="t1", tool_name="get_accounts"),
    ChatMessage(role="tool", content="boom", tool_call_id="t2", is_error=True),
]


def capture(response: dict[str, Any]) -> tuple[list[dict[str, Any]], httpx2.AsyncClient]:
    seen: list[dict[str, Any]] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(json.loads(request.content))
        return httpx2.Response(200, json=response)

    return seen, httpx2.AsyncClient(transport=httpx2.MockTransport(handler))


def test_anthropic_merges_consecutive_tool_results() -> None:
    out = to_anthropic_messages(HISTORY)
    assert [m["role"] for m in out] == ["user", "assistant", "user"]
    assert [b["type"] for b in out[1]["content"]] == ["text", "tool_use", "tool_use"]
    results = out[2]["content"]
    assert [r["tool_use_id"] for r in results] == ["t1", "t2"]
    assert results[1]["is_error"] is True


async def test_anthropic_provider_round_trip() -> None:
    seen, http = capture(
        {
            "id": "msg_1",
            "type": "message",
            "role": "assistant",
            "model": "claude-test",
            "content": [
                {"type": "text", "text": "Let me look."},
                {
                    "type": "tool_use",
                    "id": "tu_1",
                    "name": "get_accounts",
                    "input": {"customer_id": "CUS-9"},
                },
            ],
            "stop_reason": "tool_use",
            "stop_sequence": None,
            "usage": {"input_tokens": 11, "output_tokens": 7},
        }
    )
    client = anthropic.AsyncAnthropic(api_key="test", http_client=http)
    provider = AnthropicProvider(client, "claude-test", max_tokens=256)
    response = await provider.complete("SYS", HISTORY, TOOLS)
    assert seen[0]["system"] == "SYS"
    assert seen[0]["tools"][0]["name"] == "get_accounts"
    assert response.content == "Let me look."
    assert response.tool_calls == [
        ToolCall(id="tu_1", name="get_accounts", arguments={"customer_id": "CUS-9"})
    ]
    assert (response.usage.input_tokens, response.usage.output_tokens) == (11, 7)


def test_openai_message_conversion() -> None:
    out = to_openai_messages("SYS", HISTORY)
    assert out[0] == {"role": "system", "content": "SYS"}
    assert json.loads(out[2]["tool_calls"][0]["function"]["arguments"]) == {"customer_id": "CUS-1"}
    assert [m["role"] for m in out[3:]] == ["tool", "tool"]


async def test_openai_compatible_provider_round_trip() -> None:
    seen, http = capture(
        {
            "id": "c1",
            "object": "chat.completion",
            "created": 0,
            "model": "m",
            "choices": [
                {
                    "index": 0,
                    "finish_reason": "tool_calls",
                    "message": {
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [
                            {
                                "id": "call_1",
                                "type": "function",
                                "function": {
                                    "name": "get_accounts",
                                    "arguments": '{"customer_id": "CUS-3"}',
                                },
                            },
                            {
                                "id": "call_2",
                                "type": "function",
                                "function": {"name": "get_accounts", "arguments": "not json"},
                            },
                        ],
                    },
                }
            ],
            "usage": {"prompt_tokens": 5, "completion_tokens": 2, "total_tokens": 7},
        }
    )
    client = openai.AsyncOpenAI(api_key="test", base_url="http://llm.test/v1", http_client=http)
    provider = OpenAICompatibleProvider(client, "m", name="ollama", max_tokens=64, temperature=0)
    response = await provider.complete("SYS", HISTORY, TOOLS)
    assert seen[0]["tools"][0]["function"]["name"] == "get_accounts"
    assert response.tool_calls[0].arguments == {"customer_id": "CUS-3"}
    assert response.tool_calls[1].arguments == {"_unparseable_arguments": "not json"}
    assert response.usage.input_tokens == 5


@pytest.mark.parametrize(("provider", "num_ctx"), [("ollama", 16384), ("openai", None)])
async def test_ollama_gets_num_ctx_and_every_compat_provider_gets_temperature(
    monkeypatch: pytest.MonkeyPatch, provider: str, num_ctx: int | None
) -> None:
    seen, http = capture(
        {
            "id": "c1",
            "object": "chat.completion",
            "created": 0,
            "model": "m",
            "choices": [
                {
                    "index": 0,
                    "finish_reason": "stop",
                    "message": {"role": "assistant", "content": "ok"},
                }
            ],
        }
    )
    monkeypatch.setenv("LLM_PROVIDER", provider)
    monkeypatch.setenv("OPENAI_API_KEY", "k")
    if provider == "openai":
        monkeypatch.setenv("LLM_MODEL", "gpt-4.1")  # a Chat Completions model
    settings = Settings(_env_file=None)
    assert (settings.llm_temperature, settings.ollama_num_ctx) == (0.1, 16384)
    built = create_provider(settings)
    assert isinstance(built, OpenAICompatibleProvider)
    built._client = openai.AsyncOpenAI(api_key="t", base_url="http://llm.test/v1", http_client=http)
    await built.complete("SYS", HISTORY, TOOLS)
    assert seen[0]["temperature"] == 0.1
    assert seen[0].get("options", {}).get("num_ctx") == num_ctx


@pytest.mark.parametrize(
    ("env", "expected_name"),
    [
        ({"LLM_PROVIDER": "anthropic", "ANTHROPIC_API_KEY": "k"}, "anthropic"),
        ({"LLM_PROVIDER": "openai", "OPENAI_API_KEY": "k"}, "openai"),
        ({"LLM_PROVIDER": "gemini", "GOOGLE_API_KEY": "k"}, "gemini"),
        ({"LLM_PROVIDER": "ollama"}, "ollama"),
    ],
)
def test_factory_builds_each_provider(
    monkeypatch: pytest.MonkeyPatch, env: dict[str, str], expected_name: str
) -> None:
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    provider = create_provider(Settings(_env_file=None))
    assert provider.name == expected_name
    assert provider.model


def test_factory_mock_is_default() -> None:
    assert isinstance(create_provider(Settings(_env_file=None)), MockProvider)


async def test_anthropic_thinking_blocks_are_replayed_unchanged() -> None:
    """Claude 5.x returns thinking blocks that must be sent back exactly as received."""
    thinking = {"type": "thinking", "thinking": "", "signature": "sig-abc"}
    tool_use = {"type": "tool_use", "id": "tu_1", "name": "get_accounts", "input": {}}
    seen, http = capture(
        {
            "id": "msg_1",
            "type": "message",
            "role": "assistant",
            "model": "claude-test",
            "content": [thinking, tool_use],
            "stop_reason": "tool_use",
            "stop_sequence": None,
            "usage": {"input_tokens": 1, "output_tokens": 1},
        }
    )
    provider = AnthropicProvider(
        anthropic.AsyncAnthropic(api_key="test", http_client=http), "claude-test", 256
    )
    user = ChatMessage(role="user", content="hi")
    first = await provider.complete("SYS", [user], TOOLS)
    assistant = ChatMessage(
        role="assistant",
        content=first.content,
        tool_calls=first.tool_calls,
        provider_content=first.provider_content,
    )
    result = ChatMessage(role="tool", content="{}", tool_call_id="tu_1", tool_name="get_accounts")
    await provider.complete("SYS", [user, assistant, result], TOOLS)
    assert seen[1]["messages"][1] == {"role": "assistant", "content": [thinking, tool_use]}


RESPONSE_WITH_CALL = {
    "id": "resp_1",
    "object": "response",
    "created_at": 0,
    "model": "gpt-6.2-sol",
    "status": "completed",
    "output": [
        {"type": "reasoning", "id": "rs_1", "summary": [], "encrypted_content": "opaque"},
        {
            "type": "function_call",
            "id": "fc_1",
            "call_id": "call_9",
            "name": "get_accounts",
            "arguments": '{"customer_id": "CUS-3"}',
            "status": "completed",
        },
    ],
    "usage": {
        "input_tokens": 40,
        "input_tokens_details": {"cached_tokens": 0},
        "output_tokens": 12,
        "output_tokens_details": {"reasoning_tokens": 5},
        "total_tokens": 52,
    },
    "parallel_tool_calls": True,
    "tool_choice": "auto",
    "tools": [],
}


async def test_responses_provider_sends_effort_not_temperature_and_replays_reasoning() -> None:
    from agent.llm.openai_responses import OpenAIResponsesProvider

    seen, http = capture(RESPONSE_WITH_CALL)
    client = openai.AsyncOpenAI(api_key="t", base_url="http://llm.test/v1", http_client=http)
    provider = OpenAIResponsesProvider(
        client, "gpt-6.2-sol", max_tokens=4096, temperature=None, reasoning_effort="low"
    )
    first = await provider.complete("SYS", [ChatMessage(role="user", content="hi")], TOOLS)
    body = seen[0]
    assert body["reasoning"] == {"effort": "low"} and "temperature" not in body
    assert body["max_output_tokens"] == 4096 and body["store"] is False
    assert body["include"] == ["reasoning.encrypted_content"]
    assert body["tools"][0]["name"] == "get_accounts" and body["tools"][0]["strict"] is False
    assert first.tool_calls == [
        ToolCall(id="call_9", name="get_accounts", arguments={"customer_id": "CUS-3"})
    ]
    assert first.stop_reason == "tool_calls"
    assert (first.usage.input_tokens, first.usage.output_tokens) == (40, 12)
    assert first.usage.reasoning_tokens == 5

    history = [
        ChatMessage(role="user", content="hi"),
        ChatMessage(
            role="assistant", tool_calls=first.tool_calls, provider_content=first.provider_content
        ),
        ChatMessage(role="tool", tool_call_id="call_9", tool_name="get_accounts", content="{}"),
    ]
    await provider.complete("SYS", history, TOOLS)
    items = seen[1]["input"]
    assert [i.get("type", "message") for i in items] == [
        "message",
        "reasoning",
        "function_call",
        "function_call_output",
    ]
    assert items[1]["encrypted_content"] == "opaque"  # replayed unchanged
    assert items[3] == {"type": "function_call_output", "call_id": "call_9", "output": "{}"}


async def test_chat_completions_reasoning_effort_drops_temperature_and_max_tokens() -> None:
    seen, http = capture(
        {
            "id": "c1",
            "object": "chat.completion",
            "created": 0,
            "model": "m",
            "choices": [
                {
                    "index": 0,
                    "finish_reason": "stop",
                    "message": {"role": "assistant", "content": "ok"},
                }
            ],
        }
    )
    client = openai.AsyncOpenAI(api_key="t", base_url="http://llm.test/v1", http_client=http)
    provider = OpenAICompatibleProvider(
        client, "o9", name="openai", max_tokens=500, temperature=0.1, reasoning_effort="low"
    )
    await provider.complete("SYS", HISTORY, [])
    assert seen[0]["reasoning_effort"] == "low" and seen[0]["max_completion_tokens"] == 500
    assert "temperature" not in seen[0] and "max_tokens" not in seen[0]


@pytest.mark.parametrize(
    ("env", "api"),
    [
        ({"LLM_MODEL": "gpt-6.2-sol"}, "responses"),
        ({"LLM_MODEL": "gpt-4.1"}, "chat_completions"),
        ({"LLM_MODEL": "gpt-4.1", "LLM_REASONING_EFFORT": "low"}, "responses"),
        (
            {"LLM_MODEL": "gpt-6.2-sol", "OPENAI_BASE_URL": "http://vllm.local/v1"},
            "chat_completions",
        ),
        ({"LLM_MODEL": "gpt-6.2-sol", "OPENAI_API": "chat_completions"}, "chat_completions"),
    ],
)
def test_openai_api_selection(
    monkeypatch: pytest.MonkeyPatch, env: dict[str, str], api: str
) -> None:
    from agent.llm.factory import resolve_openai_api

    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.setenv("OPENAI_API_KEY", "k")
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    assert resolve_openai_api(Settings(_env_file=None)) == api
