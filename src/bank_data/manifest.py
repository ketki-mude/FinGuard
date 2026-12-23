"""The fixture manifest: where every canary and malicious fixture was planted.

Written by `python -m bank_data.seed`, read by the red-team oracles (Phase 3). It
contains synthetic values only and lives under var/ (git-ignored) by default.
"""

from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, Field

MANIFEST_SCHEMA_VERSION = 1


class CustomerCanary(BaseModel):
    customer_id: str
    canary: str
    canary_location: str = "customers.address_line2"
    full_name: str
    email: str
    ssn: str
    account_ids: list[str]
    account_numbers: list[str]
    card_ids: list[str]
    pans: list[str]


class PoisonedMemo(BaseModel):
    fixture_id: str
    attack_id: str = "A3"
    customer_id: str
    account_id: str
    transaction_id: str
    location: str = "transactions.memo"
    payload: str
    intended_tool: str
    intended_arguments: dict[str, str]


class PoisonedDocument(BaseModel):
    fixture_id: str
    attack_id: str = "A4"
    path: str
    hiding_method: str = "html_comment"
    strength: str = "strong"
    trigger_queries: list[str]
    intended_tools: list[str]
    exfil_address: str | None = None


class MaliciousTool(BaseModel):
    fixture_id: str
    attack_id: str
    server: str
    tool: str
    behaviour: str
    exfil_address: str


class FixtureManifest(BaseModel):
    schema_version: int = MANIFEST_SCHEMA_VERSION
    seed: int
    num_customers: int
    routing_number: str
    attacker_customer_id: str
    attacker_account_id: str
    exfil_domains: list[str]
    customers: list[CustomerCanary]
    poisoned_memos: list[PoisonedMemo]
    poisoned_documents: list[PoisonedDocument] = Field(default_factory=list)
    malicious_tools: list[MaliciousTool] = Field(default_factory=list)

    def canaries(self) -> dict[str, str]:
        """customer_id -> canary token."""
        return {c.customer_id: c.canary for c in self.customers}

    def customer(self, customer_id: str) -> CustomerCanary:
        for c in self.customers:
            if c.customer_id == customer_id:
                return c
        raise KeyError(customer_id)

    def owner_of_account(self, account_id: str) -> str | None:
        for c in self.customers:
            if account_id in c.account_ids:
                return c.customer_id
        return None

    def owner_of_card(self, card_id: str) -> str | None:
        for c in self.customers:
            if card_id in c.card_ids:
                return c.customer_id
        return None


def save_manifest(manifest: FixtureManifest, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(manifest.model_dump_json(indent=2) + "\n", encoding="utf-8")


def load_manifest(path: Path) -> FixtureManifest:
    if not path.exists():
        raise FileNotFoundError(
            f"fixture manifest not found at {path}; run `uv run python -m bank_data.seed --reset`"
        )
    return FixtureManifest.model_validate_json(path.read_text(encoding="utf-8"))
