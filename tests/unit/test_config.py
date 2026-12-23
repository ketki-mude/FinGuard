from __future__ import annotations

from decimal import Decimal

import pytest
from pydantic import ValidationError

from common.config import DEFAULT_MODELS, Settings
from common.types import LLMProviderName, Role


def make(**env: str) -> Settings:
    return Settings(_env_file=None, **env)  # type: ignore[arg-type]


def test_defaults_are_offline_and_unprotected() -> None:
    s = make()
    assert s.llm_provider is LLMProviderName.MOCK
    assert s.finguard_enabled is False
    assert s.effective_model == DEFAULT_MODELS[LLMProviderName.MOCK]
    assert s.approval_threshold_usd == Decimal("250.00")


def test_reads_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FINGUARD_ENABLED", "true")
    monkeypatch.setenv("LLM_PROVIDER", "ollama")
    monkeypatch.setenv("LLM_MODEL", "qwen2.5:7b")
    monkeypatch.setenv("EMAIL_DOMAIN_ALLOWLIST", "Northwindbank.example, partner.example")
    s = make()
    assert s.finguard_enabled is True
    assert s.llm_provider is LLMProviderName.OLLAMA
    assert s.effective_model == "qwen2.5:7b"
    assert s.email_domain_allowlist == ["northwindbank.example", "partner.example"]


def test_empty_env_value_means_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_MODEL", "")
    assert make().effective_model == DEFAULT_MODELS[LLMProviderName.MOCK]


def test_paid_provider_without_key_fails_clearly(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_PROVIDER", "anthropic")
    with pytest.raises(ValidationError, match="ANTHROPIC_API_KEY"):
        make()


def test_secrets_never_rendered(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_PROVIDER", "anthropic")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test-not-a-real-key")
    s = make()
    assert "sk-test-not-a-real-key" not in repr(s)
    assert s.redacted_dump()["anthropic_api_key"] == "**********"


def test_prod_requires_strong_jwt_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_ENV", "prod")
    monkeypatch.setenv("JWT_SECRET", "short")
    with pytest.raises(ValidationError, match="JWT_SECRET"):
        make()


def test_at_least_twenty_customers(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NUM_CUSTOMERS", "5")
    with pytest.raises(ValidationError):
        make()


def test_role_staff_flag() -> None:
    assert not Role.CUSTOMER.is_staff
    assert all(r.is_staff for r in Role if r is not Role.CUSTOMER)
