"""Shared enums and types used across FinGuard packages."""

from __future__ import annotations

from enum import StrEnum


class Role(StrEnum):
    """Roles carried in the JWT. See docs/SPEC.md 'Users and roles'."""

    CUSTOMER = "customer"
    SUPPORT_AGENT = "support_agent"
    FRAUD_ANALYST = "fraud_analyst"
    SUPERVISOR = "supervisor"

    @property
    def is_staff(self) -> bool:
        return self is not Role.CUSTOMER


class LLMProviderName(StrEnum):
    """Supported LLM backends. `mock` is scripted and used by all CI tests."""

    MOCK = "mock"
    ANTHROPIC = "anthropic"
    GEMINI = "gemini"
    OPENAI = "openai"  # any OpenAI-compatible endpoint
    OLLAMA = "ollama"


class AppEnv(StrEnum):
    DEV = "dev"
    TEST = "test"
    PROD = "prod"
