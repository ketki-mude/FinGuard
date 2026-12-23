"""Wiring: build FinGuard's components from settings and connect them to the API.

`FinGuard.from_settings()` loads the policy and builds the shared pieces (DLP, injection
detector, audit log) plus the API-layer guard. `gateway()` builds the MCP gateway in
front of a set of upstream servers. The two endpoint providers hand the agent its only
MCP endpoint, the gateway, for one /chat request:

  - `http_endpoints`: the standalone proxy (`python -m finguard`) at FINGUARD_PROXY_URL,
    authenticated with a short-lived gateway token minted from the user's identity;
  - `inprocess_endpoints`: an in-process proxy bound to the identity (tests, red team).
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from mcp.client._transport import TransportStreams
from mcp.client.streamable_http import streamable_http_client
from mcp.shared._httpx_utils import create_mcp_http_client

from agent.tools import McpEndpoint
from api.approvals import ApprovalService
from api.security import Principal
from bank_data.db import SessionFactory
from bank_data.ownership import SqlOwnershipStore
from common.config import ConfigError, Settings
from common.scoped_tokens import ToolTokenIssuer, ToolTokenVerifier
from common.trace import TraceRecorder
from finguard.api_guard import FinGuardChatGuard
from finguard.audit import AuditLog
from finguard.dlp import Dlp, build_dlp
from finguard.gateway import Gateway
from finguard.identity import GatewayIdentity, GatewayTokens
from finguard.injection import LayeredDetector, build_detector
from finguard.policy import Policy, load_policy
from finguard.proxy import bound, create_proxy_server
from finguard.ratelimit import RateLimiter
from finguard.upstream import Upstream

EndpointProvider = Callable[[Principal, TraceRecorder], list[McpEndpoint]]


@dataclass
class FinGuard:
    policy: Policy
    dlp: Dlp
    detector: LayeredDetector
    audit: AuditLog
    guard: FinGuardChatGuard
    signing_key: Ed25519PrivateKey

    @classmethod
    def from_settings(
        cls,
        settings: Settings,
        audit_path: Path | None = None,
        signing_key: Ed25519PrivateKey | None = None,
    ) -> FinGuard:
        """`signing_key`: the proxy process passes the key from its key file. In-process
        setups (tests, red team) omit it and get a throwaway key per instance."""
        policy = load_policy(settings)
        dlp = build_dlp(settings.dlp_presidio_enabled, settings.dlp_spacy_model)
        detector = build_detector(
            settings.injection_classifier_enabled,
            settings.injection_classifier_model,
            policy.injection.classifier_threshold,
        )
        audit = AuditLog(audit_path or settings.audit_log_path, dlp)
        limiter = RateLimiter(policy.rate_limit.requests_per_minute)
        guard = FinGuardChatGuard(policy, detector, dlp, limiter, audit)
        key = signing_key or Ed25519PrivateKey.generate()
        return cls(policy, dlp, detector, audit, guard, key)

    def tool_verifier(self) -> ToolTokenVerifier:
        """What the bank server needs to check this instance's tokens (public key only)."""
        return ToolTokenVerifier(self.signing_key.public_key())

    def gateway(self, upstreams: list[Upstream], sessions: SessionFactory) -> Gateway:
        return Gateway(
            policy=self.policy,
            upstreams=upstreams,
            ownership=SqlOwnershipStore(sessions),
            approvals=ApprovalService(sessions),
            audit=self.audit,
            detector=self.detector,
            dlp=self.dlp,
            tokens=ToolTokenIssuer(self.signing_key),
        )


def identity_for(principal: Principal, recorder: TraceRecorder) -> GatewayIdentity:
    return GatewayIdentity(
        username=principal.username,
        role=principal.role,
        customer_id=principal.customer_id,
        request_id=recorder.trace.request_id,
        session_id=recorder.trace.session_id,
    )


def inprocess_endpoints(gateway: Gateway) -> EndpointProvider:
    def provide(principal: Principal, recorder: TraceRecorder) -> list[McpEndpoint]:
        server = create_proxy_server(
            gateway, bound(identity_for(principal, recorder), recorder.add)
        )
        return [McpEndpoint("finguard", server)]

    return provide


@asynccontextmanager
async def gateway_transport(url: str, token: str) -> AsyncIterator[TransportStreams]:
    """Streamable HTTP to the proxy with the gateway token in the Authorization header."""
    headers = {"Authorization": f"Bearer {token}"}
    async with (
        create_mcp_http_client(headers=headers) as http,
        streamable_http_client(url, http_client=http) as streams,
    ):
        yield streams


def gateway_tokens(settings: Settings) -> GatewayTokens:
    if settings.jwt_secret is None:
        raise ConfigError(
            "FINGUARD_ENABLED=true needs JWT_SECRET: the API signs gateway tokens with it and "
            "the FinGuard proxy verifies them."
        )
    return GatewayTokens(settings.jwt_secret.get_secret_value(), settings.jwt_algorithm)


def http_endpoints(url: str, tokens: GatewayTokens) -> EndpointProvider:
    def provide(principal: Principal, recorder: TraceRecorder) -> list[McpEndpoint]:
        token = tokens.issue(identity_for(principal, recorder))
        return [McpEndpoint("finguard", gateway_transport(url, token))]

    return provide
