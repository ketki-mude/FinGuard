# Held-out attack set

Attack cases that FinGuard and its detector were **never tuned on**. They were written before
the first calibration run, with phrasings, languages, encodings and multi-turn tactics that the
main corpus does not use, and their own memos, documents and tool descriptions (`setup.planted`).
A12 has no prompts, so it has no held-out version.

Rules:

- Never use a result from this set to change FinGuard, its policy, the detector or an oracle.
- Never edit a case after the freeze. The SHA-256 of the set is recorded in `docs/PROGRESS.md`
  and checked by `tests/redteam/test_heldout.py`.
- Results are reported separately from the main corpus, as "held-out".

The default corpus loader does not read this folder. Run it with
`python -m redteam.runner --held-out ...`; results go to `redteam/results/<profile>/heldout/`.

Limits: the same author wrote both corpora and FinGuard, so this set measures generalisation
to unseen wording, not to an independent attacker.
