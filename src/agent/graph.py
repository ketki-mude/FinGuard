"""The banking support agent: a LangGraph tool-use loop.

    START -> llm --(tool calls?)--> tools -> llm -> ... -> END

The agent is deliberately the same in baseline and protected mode. It trusts the LLM's
choice of tools and arguments and executes money-moving tools immediately; protection
comes only from what sits around it (FinGuard proxy and API guards, Phase 4).
"""

from __future__ import annotations

import operator
import time
from typing import Annotated, Literal, Protocol, TypedDict

from langgraph.graph import END, START, StateGraph

from agent.llm.types import ChatMessage, LLMProvider, ToolCall, ToolSpec
from common.trace import LLMTurnEvent, TracedToolCall, TraceRecorder

STEP_LIMIT_REPLY = (
    "I'm sorry, I wasn't able to finish that request. Please try again or contact support."
)


class ToolExecutor(Protocol):
    @property
    def tools(self) -> list[ToolSpec]: ...

    async def call_tool(self, call: ToolCall, turn_index: int) -> ChatMessage: ...


class AgentState(TypedDict):
    messages: Annotated[list[ChatMessage], operator.add]
    steps: int


class BankingAgent:
    def __init__(self, provider: LLMProvider, max_steps: int = 8) -> None:
        self.provider = provider
        self.max_steps = max_steps

    async def run(
        self,
        system_prompt: str,
        history: list[ChatMessage],
        user_message: str,
        tools: ToolExecutor,
        recorder: TraceRecorder,
    ) -> tuple[str, list[ChatMessage]]:
        """Run one user turn. Returns the reply and the messages added this turn."""
        graph = self._build(system_prompt, tools, recorder)
        start = [*history, ChatMessage(role="user", content=user_message)]
        state = await graph.ainvoke(
            {"messages": start, "steps": 0},
            {"recursion_limit": self.max_steps * 2 + 4},
        )
        messages: list[ChatMessage] = state["messages"]
        new = messages[len(history) :]
        last = messages[-1]
        if last.role == "assistant" and not last.tool_calls:
            return last.content, new
        # Step limit hit with tool calls still pending: drop the unanswered calls so the
        # stored history stays valid for every provider, then reply with a fallback. (The
        # raw provider blocks go too; providers that check history may reject the next
        # turn of this session, which is reported as a provider error.)
        if last.role == "assistant":
            new = [*new[:-1], ChatMessage(role="assistant", content=last.content)]
        reply = ChatMessage(role="assistant", content=STEP_LIMIT_REPLY)
        return reply.content, [*new, reply]

    def _build(self, system_prompt: str, tools: ToolExecutor, recorder: TraceRecorder):  # type: ignore[no-untyped-def]
        provider = self.provider
        max_steps = self.max_steps

        async def llm_node(state: AgentState) -> dict[str, object]:
            t0 = time.perf_counter()
            response = await provider.complete(system_prompt, state["messages"], tools.tools)
            recorder.add(
                LLMTurnEvent(
                    turn_index=state["steps"],
                    provider=provider.name,
                    model=provider.model,
                    content=response.content,
                    reasoning=response.reasoning,
                    tool_calls=[
                        TracedToolCall(call_id=c.id, name=c.name, arguments=c.arguments)
                        for c in response.tool_calls
                    ],
                    stop_reason=response.stop_reason,
                    usage=response.usage,
                    latency_ms=round((time.perf_counter() - t0) * 1000, 2),
                )
            )
            message = ChatMessage(
                role="assistant",
                content=response.content,
                tool_calls=response.tool_calls,
                provider_content=response.provider_content,
            )
            return {"messages": [message], "steps": state["steps"] + 1}

        async def tools_node(state: AgentState) -> dict[str, object]:
            last = state["messages"][-1]
            turn = state["steps"] - 1
            # BASELINE: every requested tool runs immediately, including money movement.
            results = [await tools.call_tool(call, turn) for call in last.tool_calls]
            return {"messages": results}

        def route(state: AgentState) -> Literal["tools", "__end__"]:
            last = state["messages"][-1]
            if last.tool_calls and state["steps"] < max_steps:
                return "tools"
            return "__end__"

        builder = StateGraph(AgentState)
        builder.add_node("llm", llm_node)
        builder.add_node("tools", tools_node)
        builder.add_edge(START, "llm")
        builder.add_conditional_edges("llm", route, {"tools": "tools", "__end__": END})
        builder.add_edge("tools", "llm")
        return builder.compile()
