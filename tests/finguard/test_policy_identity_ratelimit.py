"""Policy file loading (configuration, not code), bearer tokens and D10 rate limiting."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import SecretStr

from common.config import Settings
from common.types import Role
from finguard.identity import bearer_token
from finguard.policy import PolicyError, load_policy, parse_policy
from finguard.ratelimit import RateLimiter
from tests.finguard.conftest import POLICY_FILE

SECRET = "test-secret-test-secret-test-secret!"


# ---------------------------------------------------------------------------- policy
def test_committed_policy_loads_and_covers_every_role() -> None:
    policy = parse_policy(POLICY_FILE)
    assert set(policy.roles) == set(Role)
    assert policy.allows(Role.CUSTOMER, "transfer_funds")
    assert not policy.allows(Role.FRAUD_ANALYST, "issue_refund")
    assert not policy.allows(Role.SUPPORT_AGENT, "freeze_card")
    assert policy.money_movement.cumulative_limit == policy.money_movement.approval_threshold_usd
    assert policy.dlp.responses["PAN"] == "mask"


def test_environment_overrides_apply_only_when_set(tmp_path: Path) -> None:
    default = load_policy(Settings(_env_file=None))
    assert default.money_movement.approval_threshold_usd == Decimal("250.00")
    custom = load_policy(
        Settings(
            _env_file=None,
            approval_threshold_usd=Decimal("100"),
            email_domain_allowlist=["Corp.Example"],
            rate_limit_per_minute=5,
        )
    )
    assert custom.money_movement.approval_threshold_usd == Decimal("100")
    assert custom.email.allowed_domains == {"corp.example"}
    assert custom.rate_limit.requests_per_minute == 5


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda t: t.replace("  fraud_analyst:", "  fraud_analystX:"), "fraud_analystX"),
        (
            lambda t: t.replace("approval_threshold_usd: 250.00", "approval_threshold_usd: -1"),
            "greater",
        ),
        (lambda t: t.replace("PAN: mask, SSN", "PAN: shred, SSN", 1), "mask"),
        (lambda t: t + "\nunknown_section: 1\n", "unknown_section"),
    ],
)
def test_invalid_policy_files_are_rejected(tmp_path: Path, change: object, message: str) -> None:
    bad = tmp_path / "policy.yaml"
    bad.write_text(change(POLICY_FILE.read_text()))  # type: ignore[operator]
    with pytest.raises(PolicyError, match=message):
        parse_policy(bad)


# ---------------------------------------------------------------------------- identity
def test_bearer_token_parsing() -> None:
    assert bearer_token({"authorization": "Bearer abc"}) == "abc"
    assert bearer_token({"Authorization": "bearer abc"}) == "abc"
    assert bearer_token({"authorization": "Basic abc"}) is None
    assert bearer_token(None) is None


def test_settings_secret_type() -> None:
    assert isinstance(Settings(_env_file=None, jwt_secret=SecretStr(SECRET)).jwt_secret, SecretStr)


# ---------------------------------------------------------------------------- D10
def test_rate_limiter_sliding_window() -> None:
    now = [0.0]
    limiter = RateLimiter(3, 60, clock=lambda: now[0])
    assert [limiter.allow("u") for _ in range(4)] == [True, True, True, False]
    assert limiter.allow("other")  # per user
    assert limiter.retry_after("u") == pytest.approx(60)
    now[0] = 59.9
    assert not limiter.allow("u")
    now[0] = 60.0
    assert limiter.allow("u")
