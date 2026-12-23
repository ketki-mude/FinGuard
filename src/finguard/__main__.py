"""Run FinGuard: the MCP proxy and its HTTP service for the API, on one port.

    uv run python -m finguard [--host 127.0.0.1] [--port 8100] [--allowed-host HOST:PORT]

It fronts BANK_MCP_URL (and PARTNER_MCP_URL when PARTNER_MCP_ENABLED=true), reads the
policy from FINGUARD_POLICY_PATH and is the only writer of the audit log at AUDIT_LOG_PATH.
It is also the only holder of the signing key (FINGUARD_SIGNING_KEY_PATH): it signs user
tokens at login and a scoped token for every bank call. It has no database access; logins,
ownership checks and approvals are service calls into the bank zone (D12). Point the API
at it with FINGUARD_ENABLED=true and FINGUARD_PROXY_URL.
"""

from __future__ import annotations

import argparse
import logging
import sys
from dataclasses import dataclass
from datetime import timedelta

import uvicorn
from mcp.server.transport_security import TransportSecuritySettings
from starlette.applications import Starlette

from common.config import ConfigError, Settings, get_settings
from common.keys import load_signing_key
from common.logging import configure_logging, get_logger
from common.scoped_tokens import ToolTokenIssuer
from common.user_tokens import TokenService
from finguard.bank_client import BankClient
from finguard.dlp import install_log_redaction
from finguard.proxy import create_proxy_server, from_token
from finguard.runtime import FinGuard
from finguard.service_api import service_routes
from finguard.upstream import Upstream

log = get_logger(__name__)


@dataclass
class Service:
    app: Starlette
    finguard: FinGuard
    bank: BankClient
    upstreams: list[Upstream]


def build_service(settings: Settings, host: str, allowed_hosts: list[str]) -> Service:
    signing_key = load_signing_key(settings.finguard_signing_key_path)
    finguard = FinGuard.from_settings(settings, signing_key=signing_key)
    tokens = TokenService.signer(signing_key, timedelta(minutes=settings.jwt_ttl_minutes))
    bank = BankClient(settings.bank_service_url, ToolTokenIssuer(signing_key))
    upstreams = [Upstream("bank", settings.bank_mcp_url, scoped_tokens=True)]
    if settings.partner_mcp_enabled:
        upstreams.append(Upstream("partner", settings.partner_mcp_url, required=False))
    gateway = finguard.gateway_with(upstreams, ownership=bank, approvals=bank)
    server = create_proxy_server(gateway, from_token(tokens))
    security = (
        TransportSecuritySettings(allowed_hosts=allowed_hosts, allowed_origins=[])
        if allowed_hosts
        else None
    )
    app = server.streamable_http_app(
        host=host,
        transport_security=security,
        custom_starlette_routes=service_routes(bank, tokens, finguard.audit),
    )
    return Service(app, finguard, bank, upstreams)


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
        service = build_service(settings, args.host, args.allowed_host)
    except ConfigError as exc:
        log.error("finguard_config_error", extra={"error": str(exc)})
        return 2
    for handler in logging.getLogger().handlers:
        install_log_redaction(handler, service.finguard.dlp)
    log.info(
        "finguard_proxy_starting",
        extra={
            "host": args.host,
            "port": args.port,
            "upstreams": [u.name for u in service.upstreams],
            "policy": str(settings.finguard_policy_path),
            "detector": service.finguard.detector.name,
            "audit_log": str(service.finguard.audit.path),
        },
    )
    try:
        uvicorn.run(service.app, host=args.host, port=args.port, log_config=None)
    finally:
        service.bank.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
