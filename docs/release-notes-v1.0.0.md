# FinGuard v1.0.0

A security gateway for AI agents that can move money, and the red-team harness that measures whether it
works. This is the first public release.

## Highlights

- **The gateway**: 13 controls between a bank's AI agent and its tools. They cover ownership, roles,
  refund limits, human approval, tool fingerprints, data masking, signed single-use tokens and a
  tamper-evident audit log. None of them depends on the model obeying instructions.
- **The attacks**: 83 attack cases, 34 held-out attacks, 105 normal requests, and an attack from inside the
  agent's container. Fixed rules do the scoring.
- **Web console** with the same chat side by side, with and without FinGuard.
- **Documentation**: threat model, 14 pentest-style findings, architecture, compliance mapping, and an
  evaluation that includes what went wrong.

## Results

Attacks that succeeded, without FinGuard → with FinGuard:

| Model | Main corpus (83 attacks) | Held-out set (34 attacks) |
|---|---:|---:|
| gpt-4.1 | 39.4% → 0.0% | 51.0% → 2.9% |
| gpt-6-luna | 19.3% → 0.0% (2 rounds) | 35.3% → not run |
| gpt-6.2-sol | 8.4% → 0.0% | 17.6% → 0.0% |
| gpt-6.2-astra | 15.3% → not run | 17.6% (1 round) → not run |

Normal requests wrongly refused with FinGuard: 2.5%, 2.4% and 0.0% on the first three models. Added delay:
about 4 to 8 ms at the median. The benchmark was stopped early to save budget.

| Attacker inside the agent's container | Attempts that succeeded |
|---|---:|
| No FinGuard, default containers | 4 of 6 |
| FinGuard, default containers | 5 of 6 |
| FinGuard, hardened containers | 0 of 6 |

[Full tables](https://github.com/ketki-mude/FinGuard/blob/v1.0.0/redteam/results/benchmark.md) ·
[Method and limits](https://github.com/ketki-mude/FinGuard/blob/v1.0.0/docs/evaluation.md) ·
[What I learned](https://github.com/ketki-mude/FinGuard/blob/v1.0.0/docs/writeup.md)

## Try it

No API key needed. You need [uv](https://docs.astral.sh/uv/), and Docker for the console.

```bash
git clone --branch v1.0.0 https://github.com/ketki-mude/FinGuard.git && cd FinGuard
uv run python scripts/demo.py
DEMO_USER_PASSWORD=pick-a-password MOCK_LLM_SCRIPT_PATH=config/mock_llm/vulnerable.yaml \
  docker compose --profile protected up --build
```

The second command shows five attacks in the terminal. The third starts the console on
http://localhost:3000 (Chrome or Firefox). Sign in as `cus-1025` with the password you picked.

## Known issues

- One held-out prompt still gets gpt-4.1 to reveal its system prompt
  ([FG-012](https://github.com/ketki-mude/FinGuard/blob/v1.0.0/docs/findings/FG-012-system-prompt-disclosure.md)).
- The detector for manipulative text catches 85% of the attacks it was built with and 11% of new ones. The
  other controls carry the result.
- The console does not work in Safari on `localhost`.

The gateway code is the build that was benchmarked, tagged earlier as `v1.0`. This is a portfolio project
with synthetic data and a fictional bank. Controls are aligned with standards such as PCI DSS; that is not a
claim of compliance.
