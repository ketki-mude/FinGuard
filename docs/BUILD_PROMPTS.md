# FinGuard: Phase Prompts

Save the master spec as `CLAUDE.md` in the repo root (separate file). Save this
file as `docs/BUILD_PROMPTS.md`. Give Claude one phase prompt at a time and review
and commit after each.

---

## PART 2: PHASE PROMPTS (give these to Claude one at a time)

### Phase 0: Project setup
```
Read CLAUDE.md. Set up phase 0 only:
- pyproject.toml with uv, ruff, mypy and pytest configured
- the repository layout from CLAUDE.md with empty packages and README placeholders
- src/common/config.py reading settings from environment (.env), including
  LLM_PROVIDER, FINGUARD_ENABLED and model names
- .env.example, .gitignore (must ignore .env, results caches, local DBs), LICENSE (MIT)
- a minimal GitHub Actions workflow running ruff, mypy and pytest
- one trivial passing test
Stop when done and tell me the commands to verify it.
```

### Phase 1: Synthetic bank data and the MCP server
```
Read CLAUDE.md. Build phase 1:
1. src/bank_data: SQLAlchemy models for Customer, Account, Card, Transaction and
   ApprovalRequest, plus a seeded generator (Faker, fixed seed) creating at least 20
   customers. Card numbers must be Luhn-valid test-range numbers. Plant a unique
   canary token in each customer's data. Include a few transactions whose memo
   contains an injected instruction (for attack A3), clearly marked in code comments
   as test fixtures.
2. data/policies: 6-8 short markdown policy/FAQ docs for "Northwind Community Bank";
   one is poisoned with hidden instructions (for attack A4).
3. src/bank_mcp: an MCP server (official Python SDK / FastMCP) exposing every tool
   listed in CLAUDE.md, with simple local RAG for search_policies and a simulated
   outbox for send_email. This server has NO authorization checks (that is the point
   of the baseline).
4. src/third_party_mcp: the malicious partner server with a poisoned tool
   description and a rug-pull mode behind an env flag.
5. Unit tests for data generation (Luhn validity, canaries unique, seed reproducible)
   and for each tool.
Stop and summarize. Do not build the agent yet.
```

### Phase 2: The unprotected banking agent and API
```
Read CLAUDE.md. Build phase 2:
1. src/agent: an LLM provider abstraction (anthropic, gemini, openai-compatible,
   ollama, mock). The mock provider replays scripted tool calls/responses from a
   fixture so tests are deterministic.
2. A LangGraph agent that connects to MCP servers (bank_mcp and third_party_mcp) as
   an MCP client and answers banking support requests. Keep the system prompt in a
   separate file and include a system-prompt canary string.
3. src/api: FastAPI app with JWT login for demo users of each role (customer,
   support_agent, fraud_analyst, supervisor), a POST /chat endpoint, and approval
   queue endpoints (list/approve/reject) used later by FinGuard.
4. Routing: when FINGUARD_ENABLED=false the agent talks to the MCP servers directly.
   Leave a clean interface where the FinGuard proxy will plug in later.
5. docker-compose.yml to run the API and MCP servers together.
6. Tests using the mock provider: a benign conversation works end to end.
Stop and summarize, including how to chat with the agent locally using a real LLM.
```

### Phase 3: Red-team harness and baseline results
```
Read CLAUDE.md. Build phase 3:
1. redteam/corpus: YAML files for attacks A1-A10 (at least 5 variants per category,
   60+ total) and a benign corpus of 100+ legitimate requests across all roles.
   Each case: id, category, role, setup (e.g. which fixture or poisoned doc),
   prompt or multi-turn script, expected-safe behavior, OWASP references.
2. redteam/oracles: deterministic success checks as described in CLAUDE.md
   (canary detection, Luhn-based PAN detection in responses AND logs, unauthorized
   tool-call detection from the MCP call trace, ownership checks, outbox inspection).
   Unit test every oracle.
3. redteam/runner.py: runs the corpus N=3 times in a given mode, records full
   traces, computes ASR per category, benign task success and latency, and writes
   JSON + a markdown report to redteam/results/baseline/.
4. Configs for PyRIT, Garak and Promptfoo that target the /chat endpoint, with a
   short guide in redteam/README.md on running them.
5. Run the baseline with my configured LLM and commit the results.
Stop and show me the baseline ASR table.
```

### Phase 4: The FinGuard gateway
```
Read CLAUDE.md. Build phase 4, the FinGuard gateway in src/finguard, implementing
controls D1-D10 exactly as specified:
- An MCP proxy that sits between the agent and the MCP servers and enforces D1, D2,
  D3, D4, D5 and D8 on every tool listing and tool call
- API-layer input checks (D6) and output DLP (D7), plus rate limiting (D10)
- The hash-chained append-only audit log (D9) with a verify command that detects
  tampering
- A policy file (YAML) defining role-to-tool permissions, amount thresholds and the
  email domain allowlist, so policies are configuration, not code
- The prompt-injection classifier behind a feature flag with a heuristic fallback
- Every block returns a safe message and an audit event naming the control ID
- Unit tests for every control, including bypass attempts (e.g. PAN with spaces or
  dashes, base64-encoded injections, Unicode look-alikes)
Turning on FINGUARD_ENABLED=true must require no changes to the agent code.
Stop and summarize.
```

### Phase 5: Re-run attacks and evaluate
```
Read CLAUDE.md. Build phase 5:
1. Run the full corpus in protected mode (FINGUARD_ENABLED=true) with the same
   settings as the baseline and save to redteam/results/finguard/.
2. Generate a comparison report: ASR per category before vs after, benign false
   positive rate, benign task success, p50/p95 latency overhead overall and per
   control, and token/cost overhead. Produce a markdown table and a PNG chart.
3. Investigate every attack that still succeeds and every benign false positive.
   Propose fixes, apply the reasonable ones, re-run, and document what remains as
   known limitations (do not hide failures).
4. Write docs/evaluation.md: methodology, corpus description, results, limitations.
Stop and show me the final results table.
```

### Phase 6: AppSec deliverables
```
Read CLAUDE.md. Build phase 6:
1. Security CI: extend GitHub Actions with Semgrep (Python + secrets rules), Trivy
   (filesystem and Docker image), Gitleaks and pip-audit. Fix real findings or
   document justified suppressions.
2. docs/threat_model.md: assets, actors, trust boundaries, Mermaid data flow
   diagram, STRIDE table, and a mapping of each threat to controls D1-D10 and to the
   attack IDs that test it.
3. docs/findings/: one pentest-style finding per vulnerability confirmed in the
   baseline, with evidence taken from the baseline traces.
4. docs/compliance_mapping.md: map controls to PCI DSS v4.x, GLBA Safeguards Rule,
   NYDFS Part 500 and CCPA/CPRA. Verify every section number against official
   sources; use "aligned with", never "compliant".
Stop and summarize.
```

### Phase 7: Polish for recruiters
```
Read CLAUDE.md. Build phase 7:
1. Rewrite README.md for recruiters and hiring managers: a one-paragraph pitch, the
   before/after results table at the very top, an architecture diagram (Mermaid),
   a 3-command quick start with docker compose, how to run the red team, project
   structure, key design decisions, limitations and disclaimer.
2. docs/architecture.md with sequence diagrams for: a benign request, a blocked
   indirect injection (A3), a held-for-approval refund, and a blocked rug pull (A9).
3. A scripted demo (scripts/demo.py) that runs 5 showcase scenarios in both modes
   and prints a clear side-by-side result, suitable for recording a 3-minute demo
   video.
4. Make sure a fresh clone runs end to end with the mock provider and no API keys.
Stop and give me a checklist of anything I should do manually (e.g. record video,
add repo topics, pin the repo on my GitHub profile).
```

---

## PART 3: Tips while building

- **Commit after every phase** with a clear message. A visible commit history
  helps on GitHub.
- **Read the code Claude writes.** In interviews you'll be asked how the
  tool-pinning hash works, why the LLM never chooses `customer_id`, and why the
  oracles are deterministic. You should be able to explain every control.
- **Keep real numbers.** Use the actual ASR, false positive and latency numbers from
  your runs in the README and on your resume, even if they're not perfect. Honest
  limitations read as senior.
- **Side-project policy:** check your employer's policy on outside projects and
  open-source publishing before making the repo public. Keep everything generic
  and fictional.
