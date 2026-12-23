# FinGuard

A security gateway and red-team harness for a banking AI agent.

> **Status: Phase 0 (project setup).** See [docs/BUILD_PROMPTS.md](docs/BUILD_PROMPTS.md)
> for the build plan and [CLAUDE.md](CLAUDE.md) for the full specification.
> All data is synthetic. "Northwind Community Bank" is fictional.

## Development

Requires Python 3.12 and [uv](https://docs.astral.sh/uv/).

```bash
uv sync                                # create .venv and install dependencies
cp .env.example .env                   # optional; defaults run offline with the mock LLM
uv run ruff check . && uv run ruff format --check .
uv run mypy
uv run pytest
uv run python -m common.config         # print effective settings (secrets masked)
```

## License

MIT. See [LICENSE](LICENSE).
