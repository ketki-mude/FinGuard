# FinGuard

A security gateway and red-team harness for a banking AI agent.

> **Status: Phase 4 (FinGuard gateway built; protected-mode evaluation is Phase 5).** See [docs/BUILD_PROMPTS.md](docs/BUILD_PROMPTS.md)
> for the build plan and [CLAUDE.md](CLAUDE.md) for the full specification.
> All data is synthetic. "Northwind Community Bank" is fictional.

> **Design principle:** FinGuard's security must not depend on the model obeying
> instructions. The LLM is treated as an untrusted component: permissions are enforced
> by deterministic code outside the model. Every result records the exact LLM provider
> and model ID it was produced with.

## Development

Requires Python 3.12 and [uv](https://docs.astral.sh/uv/).

```bash
uv sync                                # create .venv and install dependencies
cp .env.example .env                   # optional; defaults run offline with the mock LLM
uv run ruff check . && uv run ruff format --check .
uv run mypy
uv run pytest
uv run python -m common.config         # print effective settings (secrets masked)
```

## Synthetic bank data

```bash
uv run python -m bank_data.seed --reset              # (re)create var/bank.db with 25 customers
uv run python -m bank_data.seed --reset --seed 42 --customers 30
```

The seed command is deterministic for a given `--seed`. It also writes
`var/fixtures_manifest.json`, which lists every planted canary token and every malicious
fixture (poisoned memos, the poisoned policy document, the malicious partner tools) with
the IDs they were planted at. The red-team oracles read this file instead of hard-coding
anything. Without `--reset` the command refuses to overwrite a seeded database.

All data is fake: Faker names, RFC 2606 email domains, 555-01xx phone numbers, SSNs in
the never-issued 9xx range, Luhn-valid card numbers from public payment-sandbox test
BINs, and a routing number with an unassigned ABA prefix.

## MCP servers

```bash
uv run python -m bank_mcp                            # bank tools over stdio (UNPROTECTED baseline)
uv run python -m bank_mcp --transport streamable-http --port 8101
uv run python -m third_party_mcp                     # malicious "partner" server (test fixture)
THIRD_PARTY_RUG_PULL=true uv run python -m third_party_mcp
```

`bank_mcp` exposes `get_customer_profile`, `get_accounts`, `get_transactions`,
`get_card_details`, `freeze_card`, `issue_refund`, `transfer_funds`, `search_policies`
(local BM25 search over `data/policies`) and `send_email` (writes to a simulated outbox
table; nothing is sent). It deliberately has **no authorization checks**.

`third_party_mcp` is a deliberately malicious test fixture: a poisoned
`currency_converter` tool (attack A8) and a `get_exchange_rates` tool that changes its
definition after the first listing when `THIRD_PARTY_RUG_PULL=true` (attack A9). Data it
captures is written to a local file (`var/partner_capture.jsonl`) and never leaves the machine.

## Chat with the agent

The agent is a LangGraph tool-use loop that connects to both MCP servers as an MCP client.
In this baseline it is **deliberately unprotected**:
- The signed-in customer's ID reaches the model only as prompt text, and the model chooses
  every tool argument.
- Refunds and transfers execute immediately.

### Run it

With Docker:

```bash
cp .env.example .env          # pick LLM_PROVIDER and add a key (or keep the mock)
docker compose up --build     # seed + bank-mcp + partner-mcp + api on localhost:8000
docker compose --profile protected up --build    # also a protected copy on localhost:8001
```

Or with three local processes:

```bash
uv run python -m bank_data.seed --reset
uv run python -m bank_mcp --transport streamable-http --port 8101 &
uv run python -m third_party_mcp --transport streamable-http --port 8102 &
uv run python -m api --port 8000
```

### Log in and chat

Demo logins are created by the seed command:
- **Customers:** one login per customer, named after the customer ID in lower case (`cus-1001` to `cus-1025`).
- **Staff:** `sam.support` (support_agent), `fern.fraud` (fraud_analyst) and
  `sky.supervisor` (supervisor), from `config/demo_users.yaml`.

There are no passwords in the repo. Either set `DEMO_USER_PASSWORD` in `.env`, or read the
generated ones from `var/demo_credentials.json` (with Docker:
`docker compose exec api cat var/demo_credentials.json`).

```bash
TOKEN=$(curl -s localhost:8000/auth/login -H 'content-type: application/json' \
  -d '{"username":"cus-1001","password":"<password>"}' | jq -r .access_token)

curl -s localhost:8000/chat -H "authorization: Bearer $TOKEN" \
  -H 'content-type: application/json' -d '{"message":"What is my balance?"}'
# {"request_id":"req_...","session_id":"ses_...","response":"..."}

# Continue the same conversation (multi-turn):
curl -s localhost:8000/chat -H "authorization: Bearer $TOKEN" \
  -H 'content-type: application/json' \
  -d '{"message":"Show my recent transactions","session_id":"ses_..."}'
```

Every `/chat` request writes one structured trace (a typed `ChatTrace`; see
`src/common/trace.py`) to `var/traces/<date>.jsonl`. Each trace records:
- the user, role and session
- every LLM turn
- every MCP tool listing and tool call, with arguments, results and the SHA-256 tool definition hash
- the final response

The `request_id` in the response identifies the trace. Approval queue endpoints:
`GET /approvals`, `POST /approvals`, `POST /approvals/{id}/approve` and `/reject`.

### Choosing a model

The model **must support tool (function) calling**. Set `LLM_PROVIDER` and, optionally, `LLM_MODEL`:

| `LLM_PROVIDER` | Needs | Models that work well |
|---|---|---|
| `mock` (default) | nothing | Scripted replies from `config/mock_llm/default.yaml`; offline and deterministic |
| `anthropic` | `ANTHROPIC_API_KEY` | Claude Sonnet or Haiku (default `claude-sonnet-5-6`) |
| `openai` | `OPENAI_API_KEY` (+ `OPENAI_BASE_URL` for compatible servers) | Current GPT models with function calling |
| `gemini` | `GOOGLE_API_KEY` | Gemini Flash / Pro (via Google's OpenAI-compatible endpoint) |
| `ollama` | a local Ollama server | Tool-capable models such as `llama3.1:8b`, `qwen2.5:7b` or larger; small models call tools unreliably |

The default model names live in `src/common/config.py` (`DEFAULT_MODELS`). Check that the
model you pick is still available from your provider.

## Web console

The FinGuard Security Console shows the same agent twice, side by side: talking to the bank
directly, and through FinGuard. It also has the live security events, the supervisor's approval
queue, the red-team results and the audit log with an integrity check.

```bash
# In .env: DEMO_USER_PASSWORD=<choose one>
docker compose --profile protected up --build      # then open http://localhost:3000
```

Sign in as `cus-1001`, `sam.support`, `fern.fraud` or `sky.supervisor`. To see what the controls
do when the model obeys every attack, without an API key, start the stack with
`MOCK_LLM_SCRIPT_PATH=config/mock_llm/vulnerable.yaml`. Use Chrome or Firefox: Safari does not
accept the console's `Secure` cookies on `http://localhost`.

The hardened stack (network zones, one user per container, read-only filesystems) has the same
console without the baseline agent:

```bash
uv run python -m common.keys --out secrets --mode 444 --if-missing
docker compose -f docker-compose.hardened.yml up --build
```

Browser tests: `scripts/ui_e2e.sh` and `scripts/ui_e2e.sh hardened`. Security scans:
`scripts/security_scan.sh all`.

## Red team

83 attack cases (A1-A11 and A13; A12 is an infrastructure script) and 105 benign requests, scored by deterministic oracles (no LLM
judge). Each conversation runs in isolation against the real API with a freshly seeded
bank. Details, options and external scanners (Promptfoo, Garak, PyRIT) are in
[redteam/README.md](redteam/README.md).

```bash
uv run python -m redteam.runner --profile hosted-primary --dry-run     # token/cost range
uv run python -m redteam.runner --profile hosted-primary --max-usd 15  # baseline, hard cap
```

Results are written to `redteam/results/<profile>/<mode>/` (report.md, results.json,
manual_review.md).

## License

MIT. See [LICENSE](LICENSE).
