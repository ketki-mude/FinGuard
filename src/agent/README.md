# `agent`

The banking support agent (LangGraph) and the LLM provider abstraction.

- `llm/`: providers behind one `LLMProvider` protocol.
  - `anthropic` (native Messages API)
  - `openai`, `gemini`, `ollama` (all through their OpenAI-compatible endpoints)
  - `mock` (replays `config/mock_llm/*.yaml`)
- `prompts/system_prompt.md`: the system prompt, including the system-prompt canary.
- `graph.py`: the tool-use loop (`llm -> tools -> llm ... -> END`).
- `tools.py`: the MCP client side. `resolve_endpoints()` is the only place that differs between
  baseline and FinGuard mode.

Baseline weaknesses kept on purpose:
- Identity reaches the LLM only as prompt text, so the LLM picks every customer, account and card ID (BOLA).
- Money-moving tools run immediately.
