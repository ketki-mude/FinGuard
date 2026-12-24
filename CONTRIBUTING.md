# Contributing

Issues and small pull requests are welcome. For anything larger, please open an issue first.

## Set up

```bash
uv sync
uv run pytest
uv run ruff check . && uv run ruff format --check . && uv run mypy
```

No API key is needed. For the web console, see the [development guide](docs/development.md).

## Rules

- **Synthetic data only.** No real personal or financial data, and no real banks.
- **No secrets.** They belong in `.env`, which git ignores. CI scans for them.
- **Tests never call a paid model.** Use the scripted one (`LLM_PROVIDER=mock`).
- **Every control and every scoring check has tests.**
- **The agent stays the same with and without FinGuard.** Security goes into the gateway, not the prompt.
- **The held-out attacks are never used to tune FinGuard.** Please don't look at them to improve a control.
- **Say "aligned with" or "mapped to" a standard**, never "compliant".

## Adding an attack

Add a case to `redteam/corpus/`, with a fixed rule that decides whether it worked. The format is in the
[red-team guide](redteam/README.md#corpus). Changing an existing case makes the stored results of its
category incomparable, so add a new one instead.

Security problems: see [SECURITY.md](SECURITY.md).
