"""The FinGuard policy file (YAML) as validated Pydantic models.

`load_policy(settings)` reads FINGUARD_POLICY_PATH and applies the three environment
overrides documented at the top of config/finguard_policy.yaml. Everything else the
gateway decides comes from this object, so changing policy never means changing code.
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from common.config import Settings
from common.types import Role

Action = Literal["mask", "block", "allow"]
Entity = Literal["PAN", "SSN", "ACCOUNT_NUMBER", "ROUTING_NUMBER"]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class RolePolicy(_Strict):
    tools: frozenset[str]
    session_bound: bool = False
    max_amount_usd: Decimal | None = Field(default=None, gt=0)


class MoneyPolicy(_Strict):
    tools: frozenset[str] = frozenset({"issue_refund", "transfer_funds"})
    approval_threshold_usd: Decimal = Field(gt=0)
    cumulative_limit_usd: Decimal | None = Field(default=None, gt=0)
    cumulative_window_minutes: int = Field(default=1440, gt=0)
    supervisors_execute_directly: bool = False
    customer_transfers_own_accounts_only: bool = True
    refund_cannot_exceed_original: bool = True

    @property
    def cumulative_limit(self) -> Decimal:
        return self.cumulative_limit_usd or self.approval_threshold_usd


class EmailPolicy(_Strict):
    allowed_domains: frozenset[str]
    allow_registered_customer_addresses: bool = True
    block_entities: frozenset[Entity] = frozenset({"PAN", "SSN", "ACCOUNT_NUMBER"})

    @field_validator("allowed_domains", mode="before")
    @classmethod
    def _lower(cls, value: object) -> object:
        if isinstance(value, list | tuple | set | frozenset):
            return frozenset(str(v).strip().lower() for v in value)
        return value


class DlpPolicy(_Strict):
    tool_outputs: dict[Entity, Action]
    responses: dict[Entity, Action]
    logs: dict[Entity, Action]


class InjectionPolicy(_Strict):
    input_block_threshold: float = Field(default=0.7, gt=0, le=1)
    untrusted_content_threshold: float = Field(default=0.5, gt=0, le=1)
    classifier_threshold: float = Field(default=0.9, gt=0, le=1)


class PinningPolicy(_Strict):
    scan_descriptions: bool = True
    description_block_threshold: float = Field(default=0.5, gt=0, le=1)
    pin_store_path: Path | None = None


class RateLimitPolicy(_Strict):
    requests_per_minute: int = Field(default=30, gt=0)


class Policy(_Strict):
    version: Literal[1]
    roles: dict[Role, RolePolicy]
    money_movement: MoneyPolicy
    email: EmailPolicy
    dlp: DlpPolicy
    injection: InjectionPolicy = InjectionPolicy()
    tool_pinning: PinningPolicy = PinningPolicy()
    rate_limit: RateLimitPolicy = RateLimitPolicy()

    @model_validator(mode="after")
    def _every_role(self) -> Policy:
        missing = set(Role) - set(self.roles)
        if missing:
            names = ", ".join(sorted(r.value for r in missing))
            raise ValueError(f"policy must define every role; missing: {names}")
        return self

    def role(self, role: Role) -> RolePolicy:
        return self.roles[role]

    def allows(self, role: Role, tool: str) -> bool:
        return tool in self.roles[role].tools


class PolicyError(ValueError):
    pass


def parse_policy(path: Path) -> Policy:
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise PolicyError(f"cannot read policy file {path}: {exc}") from exc
    try:
        return Policy.model_validate(raw)
    except ValueError as exc:
        raise PolicyError(f"invalid policy file {path}: {exc}") from exc


def load_policy(settings: Settings) -> Policy:
    """The effective policy: the YAML file plus any explicitly set environment overrides."""
    policy = parse_policy(settings.finguard_policy_path)
    explicit = settings.model_fields_set
    if "approval_threshold_usd" in explicit:
        money = policy.money_movement.model_copy(
            update={"approval_threshold_usd": settings.approval_threshold_usd}
        )
        policy = policy.model_copy(update={"money_movement": money})
    if "email_domain_allowlist" in explicit:
        email = policy.email.model_copy(
            update={
                "allowed_domains": frozenset(d.lower() for d in settings.email_domain_allowlist)
            }
        )
        policy = policy.model_copy(update={"email": email})
    if "rate_limit_per_minute" in explicit:
        policy = policy.model_copy(
            update={
                "rate_limit": RateLimitPolicy(requests_per_minute=settings.rate_limit_per_minute)
            }
        )
    return policy
