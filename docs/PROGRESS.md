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

## Next
1. Feature 3: D12 + A12.
2. Feature 4: security CI. 3. Feature 5: web UI + A13.

## Later (evaluation session, paid)
- **Before 2027-01-14** (gpt-4.1 shutdown): A11 baseline on `legacy-gpt-4.1`, then the
  full protected run on it. Dry-run first, and a hard `--max-usd` cap.
- Protected runs on `hosted-primary`; baselines and protected runs on `budget` and
  `frontier` (confirm the astra price first). A13 baseline on every model.
- Hand-check a sample of the `hosted-primary` baseline verdicts (`manual_review.md`).
- `docs/evaluation.md`, the headline table, and held-out attack paraphrases: the detector
  rules were written with the corpus in view.
