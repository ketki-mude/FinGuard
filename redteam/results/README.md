# Results

Committed red-team reports, one folder per evaluation profile and mode:
`<profile>/baseline/` and `<profile>/finguard/` (profiles in `config/eval_profiles.yaml`).
`hosted-primary/baseline/` is the Phase 3 gpt-4.1 baseline; its `meta.json` was
backfilled on 2026-12-23 with the profile fields (`profile`, `api`, `reasoning_effort`,
`context_size`, `category_hashes`) after checking that the corpus hash is unchanged.

Each folder holds `meta.json`, `runs.jsonl`, `traces.jsonl.gz`, `results.json`,
`report.md`, `manual_review.md` and optionally `review_notes.yaml`. All data is synthetic.
