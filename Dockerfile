# FinGuard demo image: one image, one role per container (seed, bank-mcp, partner-mcp,
# finguard, api, egress-proxy). The hardened compose file runs each role as its own user.
FROM ghcr.io/astral-sh/uv:0.13.14@sha256:c27ad011934a5ce853963fef628d402706dac38f6621bf9ccdae416e8fb225e8 AS uv

FROM python:3.12-slim@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76 AS build
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/app/.venv
WORKDIR /app
# Dependencies first for layer caching.
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --locked --no-dev --no-install-project
COPY src ./src
RUN uv sync --locked --no-dev

FROM python:3.12-slim@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PATH=/app/.venv/bin:$PATH
WORKDIR /app
# The application is owned by root and read-only to the users below. Each data directory
# belongs to one user: a named volume mounted there takes over its owner and mode.
RUN useradd --no-create-home --uid 10001 app \
    && useradd --no-create-home --uid 10002 bank \
    && useradd --no-create-home --uid 10003 finguard \
    && useradd --no-create-home --uid 10004 partner \
    && useradd --no-create-home --uid 10005 egress \
    && useradd --no-create-home --uid 10007 ingress \
    && install -d -o app -g app /app/var \
    && install -d -m 700 -o bank -g bank /data/bank \
    && install -d -m 700 -o finguard -g finguard /data/audit
COPY --from=build /app/.venv ./.venv
COPY src ./src
COPY config ./config
COPY data ./data

USER 10001
EXPOSE 8000 8100 8101 8102 3128
CMD ["python", "-m", "api", "--host", "0.0.0.0", "--port", "8000"]
