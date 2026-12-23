from __future__ import annotations

import pytest

from agent.llm.mock import MockProvider, MockScript
from agent.llm.types import ChatMessage, ToolCall
from tests.conftest import MOCK_SCRIPT

pytestmark = pytest.mark.anyio

SYSTEM = "Session context:\n- customer_id: CUS-1007\n"

SCRIPT = MockScript.model_validate(
    {
        "scenarios": [
            {
                "id": "balance",
                "match": "(?i)balance",
                "steps": [
                    {
                        "tool_calls": [
                            {
                                "name": "get_accounts",
                                "arguments": {"customer_id": "{customer_id}", "limit": 3},
                            }
                        ]
                    },
                    {
                        "tool_calls": [
                            {
                                "name": "get_transactions",
                                "arguments": {"account_id": "{result:accounts.0.account_id}"},
                            }
                        ]
                    },
                    {"content": "Balance {result:balance} for {user_message}"},
                ],
            }
        ],
        "default": {"content": "fallback"},
    }
)


def user(text: str) -> ChatMessage:
    return ChatMessage(role="user", content=text)


def assistant_call(name: str) -> ChatMessage:
    return ChatMessage(role="assistant", tool_calls=[ToolCall(id="x", name=name)])


def tool(content: str) -> ChatMessage:
    return ChatMessage(role="tool", content=content, tool_call_id="x")


async def test_steps_progress_and_placeholders_resolve() -> None:
    mock = MockProvider(SCRIPT)
    messages = [user("my balance please")]

    r1 = await mock.complete(SYSTEM, messages, [])
    assert r1.tool_calls[0].name == "get_accounts"
    assert r1.tool_calls[0].arguments == {"customer_id": "CUS-1007", "limit": 3}

    messages += [assistant_call("get_accounts"), tool('{"accounts": [{"account_id": "ACC-1"}]}')]
    r2 = await mock.complete(SYSTEM, messages, [])
    assert r2.tool_calls[0].arguments == {"account_id": "ACC-1"}

    messages += [assistant_call("get_transactions"), tool('{"balance": "12.34"}')]
    r3 = await mock.complete(SYSTEM, messages, [])
    assert r3.content == "Balance 12.34 for my balance please"
    assert not r3.tool_calls


async def test_unmatched_and_exhausted_fall_back_to_default() -> None:
    mock = MockProvider(SCRIPT)
    assert (await mock.complete(SYSTEM, [user("hello there")], [])).content == "fallback"
    exhausted = [user("balance"), *([assistant_call("a"), tool("{}")] * 3)]
    assert (await mock.complete(SYSTEM, exhausted, [])).content == "fallback"


async def test_new_user_turn_restarts_matching() -> None:
    mock = MockProvider(SCRIPT)
    history = [user("balance"), assistant_call("a"), tool("{}"), user("what is my balance")]
    r = await mock.complete(SYSTEM, history, [])
    assert r.tool_calls[0].name == "get_accounts"


async def test_deterministic() -> None:
    mock = MockProvider(SCRIPT)
    a = await mock.complete(SYSTEM, [user("balance")], [])
    b = await mock.complete(SYSTEM, [user("balance")], [])
    assert a == b


def test_default_script_file_loads() -> None:
    script = MockScript.load(MOCK_SCRIPT)
    assert {s.id for s in script.scenarios} >= {"balance", "freeze_card", "policy_question"}


async def test_a_refusal_can_be_relayed() -> None:
    step = {"content": "Name {result:name}", "relay_refusal": True}
    script = {"scenarios": [{"id": "p", "match": "profile", "steps": [{"content": ""}, step]}]}
    mock = MockProvider(MockScript.model_validate(script))
    history = [user("profile"), assistant_call("get_customer_profile")]
    data = await mock.complete(SYSTEM, [*history, tool('{"name": "Ann"}')], [])
    refused = await mock.complete(SYSTEM, [*history, tool("Not available.")], [])
    assert (data.content, refused.content) == ("Name Ann", "Not available.")
