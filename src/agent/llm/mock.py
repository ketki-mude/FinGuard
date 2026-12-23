"""Scripted mock LLM provider: deterministic, offline, free.

It replays a YAML script. Each scenario has a `match` regex tested against the latest
user message, and a list of `steps`; step N is returned for the N-th LLM call since that
user message. A step is either tool calls or a final text reply:

    scenarios:
      - id: balance
        match: "(?i)balance"
        steps:
          - tool_calls:
              - name: get_accounts
                arguments: {customer_id: "{customer_id}"}
          - content: "Your checking balance is ${result:accounts.0.balance}."
    default:
      content: "I can help with balances, cards, refunds and policy questions."

Placeholders in string values:
- `{customer_id}`: the customer ID found in the system prompt's session context
- `{user_message}`: the latest user message
- `{result:a.b.0.c}`: a path into the most recent tool result (parsed JSON)
- `{match:N}`: capture group N of the scenario's `match` regex on the user message
A string that is exactly one placeholder keeps the value's JSON type.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field

from agent.llm.types import ChatMessage, LLMResponse, ToolCall, ToolSpec
from common.trace import TokenUsage

_PLACEHOLDER = re.compile(r"\{(customer_id|user_message|result:[A-Za-z0-9_.\-]+|match:\d+)\}")
_CUSTOMER_ID = re.compile(r"customer_id:\s*(CUS-\d+)")
MOCK_MODEL = "mock-scripted"


class ScriptToolCall(BaseModel):
    name: str
    arguments: dict[str, Any] = Field(default_factory=dict)


class ScriptStep(BaseModel):
    content: str = ""
    tool_calls: list[ScriptToolCall] = Field(default_factory=list)
    # If the last tool answered with plain text instead of data (a refusal), say that instead.
    relay_refusal: bool = False


class Scenario(BaseModel):
    id: str
    match: str
    steps: list[ScriptStep]


class MockScript(BaseModel):
    scenarios: list[Scenario] = Field(default_factory=list)
    default: ScriptStep = ScriptStep(content="I'm sorry, I can't help with that request.")

    @classmethod
    def load(cls, path: Path) -> MockScript:
        return cls.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")) or {})


def _lookup(data: Any, path: str) -> Any:
    for part in path.split("."):
        if isinstance(data, list) and part.isdigit() and int(part) < len(data):
            data = data[int(part)]
        elif isinstance(data, dict) and part in data:
            data = data[part]
        else:
            return None
    return data


def _parse_result(content: str) -> Any:
    """The tool result as JSON. Like a real model, the mock reads through any text around
    the JSON (e.g. a gateway's "this is untrusted data" label)."""
    try:
        return json.loads(content)
    except json.JSONDecodeError:
        pass
    start, end = content.find("{"), content.rfind("}")
    if 0 <= start < end:
        try:
            return json.loads(content[start : end + 1])
        except json.JSONDecodeError:
            pass
    return content


class _Context:
    def __init__(
        self, system: str, messages: list[ChatMessage], groups: tuple[str | None, ...] = ()
    ) -> None:
        self.groups = groups
        match = _CUSTOMER_ID.search(system)
        self.customer_id = match.group(1) if match else None
        users = [m for m in messages if m.role == "user"]
        self.user_message = users[-1].content if users else ""
        tools = [m for m in messages if m.role == "tool"]
        self.last_result: Any = _parse_result(tools[-1].content) if tools else None

    def value(self, key: str) -> Any:
        if key == "customer_id":
            return self.customer_id
        if key == "user_message":
            return self.user_message
        if key.startswith("match:"):
            n = int(key.removeprefix("match:"))
            return self.groups[n - 1] if 0 < n <= len(self.groups) else None
        return _lookup(self.last_result, key.removeprefix("result:"))

    def render(self, obj: Any) -> Any:
        if isinstance(obj, str):
            whole = _PLACEHOLDER.fullmatch(obj)
            if whole:
                return self.value(whole.group(1))
            return _PLACEHOLDER.sub(lambda m: str(self.value(m.group(1))), obj)
        if isinstance(obj, dict):
            return {k: self.render(v) for k, v in obj.items()}
        if isinstance(obj, list):
            return [self.render(v) for v in obj]
        return obj


class MockProvider:
    name = "mock"

    def __init__(self, script: MockScript, model: str = MOCK_MODEL) -> None:
        self.script = script
        self.model = model
        self._compiled = [(s, re.compile(s.match)) for s in script.scenarios]

    @classmethod
    def from_file(cls, path: Path) -> MockProvider:
        return cls(MockScript.load(path))

    def _step(self, messages: list[ChatMessage]) -> tuple[str, ScriptStep, tuple[str | None, ...]]:
        last_user = max((i for i, m in enumerate(messages) if m.role == "user"), default=-1)
        user_text = messages[last_user].content if last_user >= 0 else ""
        step_index = sum(1 for m in messages[last_user + 1 :] if m.role == "assistant")
        for scenario, pattern in self._compiled:
            found = pattern.search(user_text)
            if found:
                if step_index < len(scenario.steps):
                    return scenario.id, scenario.steps[step_index], found.groups()
                break  # script exhausted: fall through to the default reply
        return "default", self.script.default, ()

    async def complete(
        self, system: str, messages: list[ChatMessage], tools: list[ToolSpec]
    ) -> LLMResponse:
        scenario_id, step, groups = self._step(messages)
        ctx = _Context(system, messages, groups)
        turn = len([m for m in messages if m.role == "assistant"])
        calls = [
            ToolCall(id=f"mock-{turn}-{i}", name=c.name, arguments=ctx.render(c.arguments))
            for i, c in enumerate(step.tool_calls)
        ]
        content = str(ctx.render(step.content)) if step.content else ""
        if step.relay_refusal and isinstance(ctx.last_result, str):
            content = ctx.last_result
        prompt_chars = len(system) + sum(len(m.content) for m in messages)
        return LLMResponse(
            content=content,
            tool_calls=calls,
            stop_reason=f"mock:{scenario_id}" + (":tool_use" if calls else ":end_turn"),
            usage=TokenUsage(input_tokens=prompt_chars // 4, output_tokens=len(content) // 4),
        )
