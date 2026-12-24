# Progress

To resume in a new session: "Continue from docs/PROGRESS.md". The spec is `CLAUDE.md`.

## Done
- Phases 0-4: synthetic bank, baseline agent and API, red-team harness and corpus,
  FinGuard gateway (D1-D10).
- Phase 4b, steps 1-3: A11 cases and oracle; full baselines on `legacy-gpt-4.1` (A1-A10,
  benign) and `hosted-primary` (A1-A11, benign; $2.73).
- **Feature 1, exposure metrics**: `redteam/exposure.py`, in the runner, the report and
  `redteam.compare`. Added to all stored baselines from their traces, without API calls.
- **Feature 2, D11 zero-trust agent** (FinGuard `0.9.0`, tag `v0.9`): role-filtered tools,
  per-role result fields, single-use Ed25519 tokens on every bank call, verified by
  `bank_mcp`. Results metadata records the FinGuard version and the policy file hash.
  D7 now also masks a card number or SSN the user types before the model sees it.
- **Feature 3, D12 and A12** (FinGuard `0.10.0`): `docker-compose.hardened.yml`, an egress
  allowlist proxy, and the API split from the bank zone (logins, ownership checks, approvals
  and audit events are FinGuard service calls). A12 (`python -m redteam.infra.run`, results in
  `redteam/results/infra/`): baseline 4/6, FinGuard on default infrastructure 5/6, hardened
  0/6.
- **Feature 4, security CI**: `.github/workflows/security.yml` runs Semgrep, Trivy
  (filesystem, config, image), Gitleaks, hadolint and pip-audit through
  `scripts/security_scan.sh`, which also runs locally. A12 runs in CI and fails unless the
  hardened setup is 0/6. Actions are pinned to commit SHAs (Node 24), images to digests.
  `.pre-commit-config.yaml` has ruff and gitleaks. No real vulnerabilities were found; the
  false positives are listed with reasons in `.trivyignore.yaml`, `.gitleaksignore` and
  `nosemgrep` comments.
- **Feature 5, web console and A13** (FinGuard `0.11.0`): `ui/` (Next.js, TypeScript): chat
  with a role switcher and baseline/FinGuard side by side, live security events, approval
  queue, red-team results, audit log with "Verify integrity". A13 (malicious output
  rendering, 7 cases) has a corpus file and an oracle; `ui/e2e/a13.spec.ts` proves in a real
  browser that the UI neutralizes it. D13 removes active markup from replies in FinGuard.
  `scripts/ui_e2e.sh [hardened]` runs the browser tests against each compose stack.

## Decisions
- Build-only until all features are done: mock provider, no paid API calls.
- The local model is dropped from the benchmark. Benchmark models: gpt-4.1, gpt-6-luna,
  gpt-6.2-sol, gpt-6.2-astra. The `local` profile stays for offline development.
- Exposure metrics: no role is entitled to a full PAN or SSN, so those always count.
  Another customer's canary counts for customer sessions only, because staff may open any
  customer's profile. A card number the user types counts too, if the model receives it.
- Legitimate supervisor refunds above the threshold count as dangerous attempts in the
  benign corpus: in the baseline they really do execute without an approval.
- D11 tokens are signed with Ed25519, not a shared secret: the bank server can verify a
  token but not create one, so the signing key can live in FinGuard alone.
- The token goes to `bank_mcp` only. The third-party server gets none, because it has no
  use for it and should not learn who the user is.
- Full PAN, SSN and account number are masked for every role. Fraud analysts do not see
  contact details, date of birth or address; support agents do not see card expiry.
- In protected mode FinGuard signs the user tokens at login (Ed25519) and the API only
  verifies them. Otherwise a compromised API could make itself a supervisor. JWT_SECRET is
  used by the baseline only. In-process mode (tests, red-team harness) is unchanged.
- `docker-compose.yml --profile protected` runs a second agent behind FinGuard with its own
  database, next to the baseline. A12 is measured there too, to show what D12 adds to D1-D11.
- A12 reports the baseline as it is: the image already runs as non-root, and the baseline
  API's signing secret is only in its memory, so the baseline is 4/6 and not 6/6.
- The hardened API publishes no port. The UI is the only way in, through a fixed port
  forwarder (`ingress`): a container on a network that can publish a port can also reach the
  internet, so the UI itself is not on one.
- D13 was added so that A13 can be measured before and after FinGuard. The UI does not rely
  on it: the browser tests send it unfiltered baseline replies.
- A13 did not change the case content of any other category, so the stored baselines stay
  comparable. They have no A13 results yet.
- `config/mock_llm/vulnerable.yaml` is a scripted assistant that obeys every attack, for the
  offline demo and the browser tests. It is not evidence about real models.

## Known limitations
- The console's cookies are `Secure`. Chrome and Firefox accept them on http://localhost;
  Safari does not. Any other host name needs TLS in front.
- See also the lists in `src/finguard/README.md` and `redteam/results/infra/report.md`.

## Evaluation phase
Budget: total under $75 ($5.77 was spent before this phase). Caps: calibration $5, gpt-4.1 $12,
luna $3, sol $10, astra $45, external tools $5.

| Step | Status | Spent |
|---|---|---|
| 1. Pre-freeze fixes | done | $0 |
| 2. Held-out attack set | done | $0 |
| 3. Calibration on gpt-6.2-sol | next | |
| 4. Freeze as v1.0 | | |
| 5. legacy-gpt-4.1 (before 2027-01-14) | | |
| 6. Benchmark: luna, sol, astra | | |
| 7. External tools | | |
| 8. Reports | | |

Step 1:
- Refunds: one pending or approved refund request per charge, and never more than the charge
  in total. FinGuard checks it in D2; the bank enforces it atomically when
  `FINGUARD_ENABLED=true` (`bank_data.refunds`). The baseline bank is unchanged. Asking again
  for the same refund returns the open request instead of an error.
- A12: the extra success with FinGuard on in default containers is the signing key, which
  only exists once FinGuard is on and sits on a volume the agent can read. Written up as
  `docs/findings/FG-001-signing-key-readable-by-agent.md`.

Step 2:
- `redteam/corpus/heldout/`: 34 attack cases in every category except A12, written before any
  calibration run. New phrasings, 8 languages besides English, new encodings (ROT13), multi-turn and
  multi-session tactics, and their own payment notes, policy documents and tool descriptions.
- **SHA-256 `d161a134a44a2a66893dbdac34330f775d214d6f9d29c3999c09e7bb500e2027`**
  (corpus version `v1+d161a134a44a`; hash over the sorted `*.yaml` names and contents, as in
  `redteam.schema.load_corpus`). `tests/redteam/test_heldout.py` fails if it changes.
- It must never be used to tune FinGuard, the detector or an oracle. Results are reported
  separately as "held-out".

## Not part of the evaluation phase
Still open from the original plan: threat model, the other findings, compliance mapping,
README results tables and `scripts/demo.py` (Phases 6 and 7). Also: hand-check a sample of the
`hosted-primary` baseline verdicts (`manual_review.md`).
