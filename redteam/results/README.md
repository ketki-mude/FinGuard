# Results

Committed red-team reports, one folder per evaluation profile and mode:
`<profile>/baseline/` and `<profile>/finguard/` (profiles in `config/eval_profiles.yaml`).

- `legacy-gpt-4.1/baseline/`: archived Phase 3 baseline (A1-A10 and benign). OpenAI shuts
  gpt-4.1 down in the API on 2027-01-14. Its `meta.json` was backfilled on 2026-12-23 with
  the profile fields (`profile`, `api`, `reasoning_effort`, `thinking`, `context_size`,
  `category_hashes`) after checking that the corpus had not changed since the run.
- `hosted-primary/baseline/`: gpt-6.2-sol, all categories (A1-A11) and benign, 3 runs.
- `hosted-primary/pilot/`: about 20 mixed cases, one run each, to measure cost. Too small
  to read attack success rates from.

Each folder holds `meta.json`, `runs.jsonl`, `traces.jsonl.gz`, `results.json`,
`report.md`, `manual_review.md` and optionally `review_notes.yaml`. All data is synthetic.

Exposure metrics were added to these runs from their stored traces with
`uv run python -m redteam.exposure <run dir>`, which calls no provider.
