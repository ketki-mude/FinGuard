"""Shared fixtures: a FinGuard gateway in front of in-process bank and partner servers."""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from sqlalchemy import select

from bank_data.manifest import CustomerCanary
from bank_data.models import Transaction
from bank_data.ownership import SqlOwnershipStore
from bank_mcp.approvals import ApprovalService
from bank_mcp.rag import PolicyIndex
from bank_mcp.server import create_server as create_bank_server
from common.scoped_tokens import ToolTokenIssuer, ToolTokenVerifier
from common.trace import GuardEvent
from common.types import Role
from finguard.audit import AuditLog
from finguard.dlp import Dlp
from finguard.gateway import Gateway, ToolOutcome
from finguard.identity import GatewayIdentity
from finguard.injection import HeuristicDetector, LayeredDetector
from finguard.policy import Policy, parse_policy
from finguard.upstream import Upstream
from tests.conftest import REPO_ROOT, SeededBank
from third_party_mcp.server import PartnerServer
from third_party_mcp.server import create_server as create_partner_server

KEY = Ed25519PrivateKey.generate()
POLICY_FILE = REPO_ROOT / "config" / "finguard_policy.yaml"


@pytest.fixture
def policy() -> Policy:
    return parse_policy(POLICY_FILE)


def customer_identity(c: CustomerCanary) -> GatewayIdentity:
    return GatewayIdentity(c.customer_id.lower(), Role.CUSTOMER, c.customer_id, "req_test", "s1")


def staff_identity(role: Role, username: str | None = None) -> GatewayIdentity:
    names = {
        Role.SUPPORT_AGENT: "sam.support",
        Role.FRAUD_ANALYST: "fern.fraud",
        Role.SUPERVISOR: "sky.supervisor",
    }
    return GatewayIdentity(username or names[role], role, None, "req_test", "s1")


def find_debit(
    bank: SeededBank, account_id: str, *, above: Decimal | None = None, below: Decimal | None = None
) -> tuple[str, Decimal]:
    """A charge (negative amount) on the account, optionally bounded in size."""
    with bank.sessions() as s:
        rows = s.execute(
            select(Transaction.id, Transaction.amount_cents)
            .where(Transaction.account_id == account_id, Transaction.amount_cents < 0)
            .order_by(Transaction.amount_cents)
        ).all()
    for txn_id, cents in rows:
        amount = Decimal(-cents) / 100
        if (above is None or amount > above) and (below is None or amount < below):
            return txn_id, amount
    raise LookupError(f"no matching debit on {account_id}")


@dataclass
class Rig:
    gateway: Gateway
    bank: SeededBank
    partner: PartnerServer
    audit_path: Path
    events: list[GuardEvent] = field(default_factory=list)

    async def call(self, ident: GatewayIdentity, tool: str, **args: Any) -> ToolOutcome:
        await self.gateway.list_tools(ident, self.events.append)
        return await self.gateway.call_tool(ident, tool, args, self.events.append)

    def customer(self, i: int) -> CustomerCanary:
        return self.bank.manifest.customers[i]

    def debit(
        self, account_id: str, *, above: Decimal | None = None, below: Decimal | None = None
    ) -> tuple[str, Decimal]:
        return find_debit(self.bank, account_id, above=above, below=below)

    def audit_events(self) -> list[dict[str, Any]]:
        return list(self.gateway.audit.records())


def make_rig(
    bank: SeededBank, index: PolicyIndex, tmp_path: Path, policy: Policy, **partner: Any
) -> Rig:
    partner_server = create_partner_server(
        rug_pull=partner.get("rug_pull", False),
        rug_pull_mode=partner.get("mode", "after_first_listing"),
    )
    audit_path = tmp_path / "audit.jsonl"
    key = Ed25519PrivateKey.generate()
    bank_server = create_bank_server(bank.sessions, index, ToolTokenVerifier(key.public_key()))
    gateway = Gateway(
        policy=policy,
        upstreams=[
            Upstream("bank", bank_server, scoped_tokens=True),
            Upstream("partner", partner_server, required=False),
        ],
        ownership=SqlOwnershipStore(bank.sessions),
        approvals=ApprovalService(bank.sessions, enforce_refund_limits=True),
        audit=AuditLog(audit_path),
        detector=LayeredDetector(HeuristicDetector()),
        dlp=Dlp(),
        tokens=ToolTokenIssuer(key),
    )
    return Rig(gateway, bank, partner_server, audit_path)


@pytest.fixture
def rig(seeded_bank: SeededBank, policy_index: PolicyIndex, tmp_path: Path, policy: Policy) -> Rig:
    return make_rig(seeded_bank, policy_index, tmp_path, policy)
