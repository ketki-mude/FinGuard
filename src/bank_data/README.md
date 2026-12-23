# `bank_data`

Synthetic data for the fictional Northwind Community Bank.

- `models.py`: SQLAlchemy models (Customer, Account, Card, Transaction, ApprovalRequest, OutboxEmail). Money is stored in integer cents.
- `generator.py`: seeded generator (Faker + `random.Random`). Plants a canary token in every customer's `address_line2`.
- `fixtures.py`: registry of every malicious red-team fixture (poisoned memos, poisoned policy doc, malicious partner tools).
- `manifest.py`: the fixture manifest schema, plus `load_manifest()` for the red-team oracles.
- `seed.py`: CLI, `uv run python -m bank_data.seed --reset`.
- `luhn.py`: Luhn and ABA check-digit helpers.
