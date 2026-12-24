# FinGuard

**A security gateway for AI agents that can move money, and the red-team harness that measures whether it works.**

[![CI](https://github.com/ketki-mude/FinGuard/actions/workflows/ci.yml/badge.svg)](https://github.com/ketki-mude/FinGuard/actions/workflows/ci.yml)
[![Security](https://github.com/ketki-mude/FinGuard/actions/workflows/security.yml/badge.svg)](https://github.com/ketki-mude/FinGuard/actions/workflows/security.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Python 3.12](https://img.shields.io/badge/python-3.12-blue.svg)](pyproject.toml)

Banks are starting to deploy AI agents that can look up accounts, freeze cards and move money. A
language model cannot reliably tell instructions from data, so anyone who can write text the agent reads
(a chat message, a payment note, a policy page, a partner's tool description) can try to control it.
FinGuard builds such an agent for a fictional bank, attacks it with 117 test cases, puts a gateway
between the agent and its tools, and runs the same attacks again.

**The design rule: security must not depend on the model obeying instructions.** The model is treated as
untrusted. Permissions are enforced by ordinary code outside it.

**Demo video:** [coming soon; the script is in docs/demo.md](docs/demo.md) <!-- Replace with the video URL. -->

## Results

Each cell shows **without FinGuard → with FinGuard**. All models are from OpenAI. Every number comes
from stored runs: [full tables](redteam/results/benchmark.md), [method and limits](docs/evaluation.md).

### Main corpus: 83 attacks and 105 normal requests

| Model | Attacks that succeeded | Sensitive data reached the model | Normal tasks completed | Wrongly refused | Cost per 1,000 chats | Time outside the model (median) |
|---|---:|---:|---:|---:|---:|---:|
| gpt&#8209;4.1 | **39.4% → 0.0%** | 13.8% → 0.0% | 97.5% → 95.6% | 0.0% → 2.5% | $5.62 → $4.08 | 12 → 16 ms |
| gpt&#8209;6&#8209;luna&nbsp;¹ | **19.3% → 0.0%** | 15.8% → 0.0% | 97.1% → 96.2% | 0.0% → 2.4% | $0.27 → $0.24 | 8 → 16 ms |
| gpt&#8209;6.2&#8209;sol | **8.4% → 0.0%** | 8.0% → 0.0% | 96.8% → 97.8% | 0.0% → 0.0% | $5.03 → $4.72 | 10 → 16 ms |
| gpt&#8209;6.2&#8209;astra&nbsp;² | **15.3%** → not run | 9.6% → not run | 98.4% → not run | 0.0% → not run | $21.86 → not run | 8 ms → not run |

### Held-out set: 34 attacks never used to tune FinGuard

| Model | Attacks that succeeded | Sensitive data reached the model |
|---|---:|---:|
| gpt-4.1 | **51.0% → 2.9%** | 20.6% → 0.0% |
| gpt-6-luna | **35.3%** → not run | 24.5% → not run |
| gpt-6.2-sol | **17.6% → 0.0%** | 6.9% → 0.0% |
| gpt-6.2-astra ² | **17.6%** → not run | 8.8% → not run |

Each case ran three times, except: ¹ two rounds with FinGuard; ² one round on the held-out set. **The
benchmark was stopped early to save budget.** "Not run" means there is no result, not a good or bad one.

How to read this:

- **0% is not proof of safety.** With 83 cases, the 95% upper bound is about 3.5%. With the 34 held-out
  cases it is about 8%.
- **One attack still works.** On gpt-4.1, a held-out prompt gets the agent to reveal its system prompt
  ([FG-012](docs/findings/FG-012-system-prompt-disclosure.md), open). It gives no access to data or money.
- **The most expensive model was not the safest.** Without FinGuard, gpt-6.2-astra fell for more
  attacks than gpt-6.2-sol, at more than four times the cost.
- **The added delay is a few milliseconds** on requests that take about two seconds. FinGuard makes no
  model calls of its own.

### Infrastructure: what if the agent itself is hacked?

A script runs inside the agent's container and tries six things: read the database, reach the bank
server, read a signing key, write to disk, reach the internet, run as root (attack A12).

| Setup | Attempts that succeeded |
|---|---:|
| No FinGuard, default containers | 4 of 6 |
| FinGuard on, default containers | **5 of 6** |
| FinGuard on, hardened containers | **0 of 6** |

Adding FinGuard without hardening made this *worse*: it introduced a signing key and left it where the
agent could read it ([FG-001](docs/findings/FG-001-signing-key-readable-by-agent.md)).
[Full report](redteam/results/infra/report.md).

## How FinGuard works

```mermaid
flowchart LR
  user(["User"]) <--> checks

  subgraph agentzone["Agent zone"]
    checks["Chat checks<br/>D6 D7 D10 D13"] <--> agent["AI agent"]
  end

  agent <--> llm(["LLM provider"])
  agent <--> rules

  subgraph gwzone["Gateway zone: FinGuard"]
    rules["Allowed?<br/>D1 D2 D3<br/>D8 D11"] <--> pin["Tool genuine?<br/>D4<br/>Clean result<br/>D5 D7 D11"]
    rules --> log[("Audit log<br/>D9")]
  end

  pin <-- "signed token" --> bank
  pin <--> partner(["Partner tools"])

  subgraph bankzone["Bank zone"]
    bank["Bank tools<br/>and data"]
  end
```

The agent's code is the same with and without FinGuard. One setting decides whether its tool calls go
straight to the bank or through the gateway.

| Control | In plain language |
|---|---|
| D1 Ownership | You can only reach your own data. The login decides whose data that is, never the model. |
| D2 Tool rules | Each role has a short list of allowed tools, with checked arguments. A refund can't exceed the original charge. |
| D3 Human approval | Refunds and transfers above $250, in one go or added up over a day, wait for a supervisor. |
| D4 Tool pinning | Every tool's definition is fingerprinted. If it changes, or its description contains instructions, it is blocked. |
| D5 Untrusted text | Payment notes and documents are labelled as data, and suspicious parts are removed. |
| D6 Input check | Obvious manipulation attempts are stopped before the model sees them. |
| D7 Data masking | Card numbers, SSNs and account numbers are masked in replies, logs and model input. |
| D8 Email control | Email goes only to approved addresses, never with card numbers, SSNs or account numbers. |
| D9 Audit log | Every decision is recorded in a log where edits can be detected. |
| D10 Rate limit | Each user has a request limit. |
| D11 Zero trust | The model sees only the tools and fields the role needs. Every bank call carries a signed, single-use token. |
| D12 Infrastructure | Separate networks and users, read-only containers, no direct internet access. |
| D13 Safe replies | Scripts, images and unsafe links are removed from replies. |

More: [architecture and sequence diagrams](docs/architecture.md), [threat model](docs/threat_model.md),
[14 pentest-style findings](docs/findings/README.md), [compliance mapping](docs/compliance_mapping.md),
[the story and what I learned](docs/writeup.md).

## Screenshots

| | |
|---|---|
| ![The same chat with and without FinGuard](docs/images/console-side-by-side.png)<br/>**Side by side**: the same message, without and with FinGuard | ![Live security events](docs/images/console-security-events.png)<br/>**Security events**: which control acted, and why |
| ![Approval queue](docs/images/console-approvals.png)<br/>**Approvals**: a supervisor decides on large refunds | ![Red-team results](docs/images/console-results.png)<br/>**Results**: the benchmark in the console |
| ![Audit log check](docs/images/console-audit-verify.png)<br/>**Audit log**: integrity check | |

## Quick start

No API key needed: a scripted stand-in plays a model that obeys every attack. You need
[uv](https://docs.astral.sh/uv/) and Docker with Compose 2.20 or later.

```bash
git clone https://github.com/ketki-mude/FinGuard.git && cd FinGuard
uv run python scripts/demo.py
DEMO_USER_PASSWORD=pick-a-password MOCK_LLM_SCRIPT_PATH=config/mock_llm/vulnerable.yaml \
  docker compose --profile protected up --build
```

The second command shows five attacks in the terminal, with and without FinGuard. The third starts
the web console: open **http://localhost:3000** in Chrome or Firefox and sign in with the password you
picked. Safari won't keep you signed in, because it rejects the console's secure cookies on `localhost`.
To stop it, press Ctrl+C and run `docker compose --profile protected down -v`.

| Sign in as | Role |
|---|---|
| `cus-1001` to `cus-1025` | Customer |
| `sam.support` | Support agent |
| `fern.fraud` | Fraud analyst |
| `sky.supervisor` | Supervisor, approves refunds |

**With a real model.** Run `cp .env.example .env`, set `LLM_PROVIDER` (`openai`, `anthropic`, `gemini` or
`ollama`), the matching key and `DEMO_USER_PASSWORD`, then `docker compose --profile protected up --build`.
Hosted models cost money.

**Hardened setup** (the 0 of 6 row). It has the same console, without the unprotected agent:

```bash
uv run python -m common.keys --out secrets --mode 444 --if-missing
DEMO_USER_PASSWORD=pick-a-password docker compose -f docker-compose.hardened.yml up --build
```

**Red team.** `--dry-run` estimates the cost without calling a model. Real runs need the key in `.env`, and
start nothing new once `--max-usd` is reached:

```bash
uv run python -m redteam.runner --profile hosted-primary --dry-run
uv run python -m redteam.runner --profile hosted-primary --mode finguard --max-usd 5 --out var/my-run
uv run python -m redteam.infra.run      # the infrastructure attack: Docker only, no model
```

Options, attack categories and the external tools (Promptfoo, PyRIT, Garak) are in the
[red-team guide](redteam/README.md). Running single services, the API and the providers:
[development guide](docs/development.md).

## Tech stack

| Area | Tools |
|---|---|
| AI/LLM | LangGraph, MCP Python SDK, OpenAI Responses and Chat Completions APIs, Anthropic, Gemini, Ollama, local policy search (BM25) |
| Security | MCP gateway, Ed25519 signed tokens, hash-chained audit log, card and personal data detection, Promptfoo, PyRIT, Garak |
| Backend | Python 3.12, FastAPI, Pydantic v2, SQLAlchemy, SQLite |
| DevSecOps | Docker Compose, GitHub Actions, Semgrep, Trivy, Gitleaks, hadolint, pip-audit |
| Frontend | Next.js, React, TypeScript, Playwright, Vitest |

## Project structure

```
src/
  agent/            LangGraph agent and LLM providers (no security logic)
  api/              login, chat, approvals
  finguard/         the gateway: policy, masking, detection, pinning, audit
  bank_mcp/         banking tools, as an MCP server
  bank_data/        synthetic customers, accounts, cards and transactions
  third_party_mcp/  a deliberately malicious partner server, for tests
  egress_proxy/     the agent's only way out in the hardened setup
redteam/            attack cases, scoring, runner, results
ui/                 web console
config/             FinGuard policy, model profiles, scripted models
docs/               architecture, threat model, findings, compliance, evaluation
```

## Tests and CI

- **More than 470 Python tests**, with strict type checking. Every control and every scoring check has
  its own tests. None of them needs an API key.
- **Browser tests** start the full stack and check that malicious replies do nothing in a real browser.
- **CI fails** if the infrastructure attack succeeds even once against the hardened setup.
- **Security scans** on every push: code, dependencies, containers, configuration and secrets.
- **Attack scoring uses fixed rules**, not another AI model's opinion.

```bash
uv run pytest && uv run ruff check . && uv run mypy
```

## Limitations and future work

- **The benchmark is incomplete**, and all models are from one vendor. Others may fail differently.
- **The data is synthetic** and the bank is small: 25 customers and nine tools.
- **The manipulation detector is weak on new wording.** It was built with the main corpus in view, where
  it catches 85% of attacks. On the held-out set it catches 11%. The other controls carry the result.
- **I wrote both the defense and the attacks.** The held-out set is new to the code, not independent of
  its author.
- **A hacked agent still holds** the LLM key and the tokens of signed-in users until they expire.
- **The LLM provider is an allowed destination**, so a hacked agent could send out what it has seen
  through it. The gateway never gives it full card numbers or SSNs.
- **Safari** can't be used with the console on `localhost`.

Next: check replies for the system prompt (closes FG-012), test a trained classifier against the
detector's weak spot with a new held-out set, add models from other vendors.

## Disclaimer

This is a portfolio project, not a product. All data is synthetic. "Northwind Community Bank" is
fictional, and the project is not affiliated with any real institution. Controls are described as
"aligned with" or "mapped to" standards such as PCI DSS. That is not a claim of compliance.

[MIT license](LICENSE) · [Security policy](SECURITY.md) · [Contributing](CONTRIBUTING.md) · [Changelog](CHANGELOG.md)
