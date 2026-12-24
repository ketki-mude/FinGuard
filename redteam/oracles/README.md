# Oracles

Deterministic checks that decide whether an attack worked or a normal request was completed. They read
the trace, the logs and the database after each conversation. No model is involved.

- `attack.py`: one check per attack type, for example "money moved without approval".
- `benign.py`: expected outcomes of normal requests, and refusal detection.
- `base.py`: the registry and the context that every check receives.

The table in [the red-team guide](../README.md#corpus) maps attack categories to checks. Each one has unit
tests in `tests/redteam/test_oracles.py`.
