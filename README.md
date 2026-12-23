# FinGuard

A security gateway and red-team harness for a banking AI agent.

> **Status: Phase 1 (synthetic bank data + MCP servers).** See [docs/BUILD_PROMPTS.md](docs/BUILD_PROMPTS.md)
> for the build plan and [CLAUDE.md](CLAUDE.md) for the full specification.
> All data is synthetic. "Northwind Community Bank" is fictional.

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

## License

MIT. See [LICENSE](LICENSE).
