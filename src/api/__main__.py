"""Run the API: `uv run python -m api [--host 127.0.0.1] [--port 8000]`."""

from __future__ import annotations

import argparse
import logging
import sys

import uvicorn

from api.app import create_app
from api.container import build_container
from common.config import get_settings
from common.logging import configure_logging, get_logger
from finguard.dlp import Dlp, install_log_redaction

log = get_logger(__name__)


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m api")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()

    configure_logging()
    settings = get_settings()
    container = build_container(settings)
    if settings.finguard_enabled:
        # D7 for logs: mask card/SSN/account numbers in every log line of this process.
        for handler in logging.getLogger().handlers:
            install_log_redaction(handler, Dlp())
    log.info(
        "api_starting",
        extra={
            "finguard_enabled": settings.finguard_enabled,
            "llm_provider": settings.llm_provider.value,
            "model": settings.effective_model,
        },
    )
    try:
        uvicorn.run(create_app(container), host=args.host, port=args.port, log_config=None)
    finally:
        container.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
