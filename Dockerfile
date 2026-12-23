# FinGuard demo image: one image, four roles (seed, bank-mcp, partner-mcp, api).
FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.13.14 /uv /usr/local/bin/uv

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/app/.venv \
    PYTHONUNBUFFERED=1 \
    PATH=/app/.venv/bin:$PATH

WORKDIR /app

# Dependencies first for layer caching.
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --locked --no-dev --no-install-project

COPY src ./src
COPY config ./config
COPY data ./data
RUN uv sync --locked --no-dev \
    && useradd --create-home --uid 10001 app \
    && mkdir -p /app/var \
    && chown app:app /app/var

USER app
EXPOSE 8000 8101 8102
CMD ["python", "-m", "api", "--host", "0.0.0.0", "--port", "8000"]
