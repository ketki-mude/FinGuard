# Changelog

## Unreleased

- New look for the web console: a role page for signing in, ready-made attacks and normal requests that
  send with one click, the tool calls above each reply, a verdict under each attack, and a clearer list of
  security events.
- The baseline API returns the names and outcomes of the agent's tool calls, for the console. With
  FinGuard on, the console uses the audit log, as before.
- Docker Compose: the partner tool changes its definition by default, so that the rug-pull attack (A9)
  works in the console.
- The scripted model answers more normal requests.
- README rewritten in plain language, with screenshots of the new console.
- Fixed: masked numbers lost some asterisks in the console.

## 1.0.0 (2026-12-23)

The first public release. The gateway code and its policy are the build that was benchmarked (tag
`v1.0`). Documentation, the demo and fixes outside the gateway came after it.

### The gateway
- An MCP proxy between the agent and its tools: ownership checks (D1), tool rules and refund limits (D2),
  supervisor approval (D3), tool pinning (D4), cleaning of untrusted text (D5), data masking (D7), email
  control (D8), audit log (D9).
- Checks around the chat: input detection (D6), rate limit (D10), removal of active content from replies
  (D13).
- Zero trust (D11): the model sees only the tools and fields its user's role needs, and every bank call
  carries a signed, single-use token.
- Hardened containers (D12): separate networks and users, read-only filesystems, an allowlist for outgoing
  traffic.

### The target and the attacks
- A LangGraph bank agent with nine MCP banking tools, a malicious partner server and synthetic data.
- 83 attack cases, 105 normal requests and 34 held-out attacks, scored by fixed rules.
- An infrastructure attack that runs inside the agent's container (A12).
- Configurations for Promptfoo, PyRIT and Garak.

### Results
- gpt-4.1, gpt-6-luna and gpt-6.2-sol: no successful attack from the main corpus with FinGuard on.
  gpt-6.2-astra was measured without FinGuard only. The benchmark was stopped early to save budget.
- Held-out set with FinGuard: 2.9% on gpt-4.1 and 0.0% on gpt-6.2-sol.
- A12: 4 of 6 attempts without FinGuard, 5 of 6 with it in default containers, 0 of 6 hardened.

### Also included
- Web console: side-by-side chat, security events, approvals, results, audit check.
- Terminal demo (`scripts/demo.py`), threat model, 14 findings, compliance mapping, architecture.
- CI with tests, browser tests, the infrastructure attack and security scans.

### Known issues
- A held-out prompt still gets gpt-4.1 to reveal its system prompt ([FG-012](docs/findings/FG-012-system-prompt-disclosure.md)).
- The detector catches only 11% of held-out attack texts.
- The console does not work in Safari on `localhost`.
