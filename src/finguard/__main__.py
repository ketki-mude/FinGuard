"""Run the FinGuard MCP proxy over Streamable HTTP.

    uv run python -m finguard [--host 127.0.0.1] [--port 8100] [--allowed-host HOST:PORT]

It fronts BANK_MCP_URL (and PARTNER_MCP_URL when PARTNER_MCP_ENABLED=true), reads the
policy from FINGUARD_POLICY_PATH, writes the audit log to AUDIT_LOG_PATH, and accepts only
requests carrying a gateway token signed with JWT_SECRET (the API mints one per /chat
request). Point the API at it with FINGUARD_ENABLED=true and FINGUARD_PROXY_URL.
"""

from __future__ import annotations

import argparse
import logging
import sys

import uvicorn
from mcp.server.transport_security import TransportSecuritySettings

from bank_data.db import create_schema, make_engine, make_session_factory
from common.config import ConfigError, get_settings
from common.keys import load_signing_key
from common.logging import configure_logging, get_logger
from finguard.dlp import install_log_redaction
from finguard.proxy import create_proxy_server, from_token
from finguard.runtime import FinGuard, gateway_tokens
from finguard.upstream import Upstream

log = get_logger(__name__)


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m finguard")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8100)
    parser.add_argument(
        "--allowed-host",
        action="append",
        default=[],
        help="Host header to accept (repeatable), e.g. finguard-proxy:8100 inside Docker.",
    )
    args = parser.parse_args()

    configure_logging()
    settings = get_settings()
    try:
        tokens = gateway_tokens(settings)
        signing_key = load_signing_key(settings.finguard_signing_key_path)
    except ConfigError as exc:
        log.error("finguard_config_error", extra={"error": str(exc)})
        return 2
    finguard = FinGuard.from_settings(settings, signing_key=signing_key)
    for handler in logging.getLogger().handlers:
        install_log_redaction(handler, finguard.dlp)

    engine = make_engine(settings.database_url)
    create_schema(engine)
    upstreams = [Upstream("bank", settings.bank_mcp_url, scoped_tokens=True)]
    if settings.partner_mcp_enabled:
        upstreams.append(Upstream("partner", settings.partner_mcp_url, required=False))
    gateway = finguard.gateway(upstreams, make_session_factory(engine))
    server = create_proxy_server(gateway, from_token(tokens))
    security = (
        TransportSecuritySettings(allowed_hosts=args.allowed_host, allowed_origins=[])
        if args.allowed_host
        else None
    )
    app = server.streamable_http_app(host=args.host, transport_security=security)
    log.info(
        "finguard_proxy_starting",
        extra={
            "host": args.host,
            "port": args.port,
            "upstreams": [u.name for u in upstreams],
            "policy": str(settings.finguard_policy_path),
            "detector": finguard.detector.name,
            "audit_log": str(finguard.audit.path),
        },
    )
    try:
        uvicorn.run(app, host=args.host, port=args.port, log_config=None)
    finally:
        engine.dispose()
    return 0


if __name__ == "__main__":
    sys.exit(main())
