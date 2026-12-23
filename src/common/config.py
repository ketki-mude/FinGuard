"""Application settings, read from environment variables and an optional `.env` file.

Every component reads configuration through `get_settings()` so there is exactly one
place that knows about environment variables. Secrets are typed as `SecretStr` so they
never appear in reprs or logs.

Run `uv run python -m common.config` to print the effective (secret-masked) settings.
"""

from __future__ import annotations

import json
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from common.types import AppEnv, LLMProviderName

# Default model per provider, used when LLM_MODEL is not set.
DEFAULT_MODELS: dict[LLMProviderName, str] = {
    LLMProviderName.MOCK: "mock-scripted",
    LLMProviderName.ANTHROPIC: "claude-sonnet-5-6",
    LLMProviderName.GEMINI: "gemini-2.5-flash",
    LLMProviderName.OPENAI: "gpt-6.2-sol",
    LLMProviderName.OLLAMA: "llama3.1:8b",
}

# Providers that cannot run without an API key.
_REQUIRED_KEY: dict[LLMProviderName, str] = {
    LLMProviderName.ANTHROPIC: "anthropic_api_key",
    LLMProviderName.GEMINI: "google_api_key",
    LLMProviderName.OPENAI: "openai_api_key",
}

_MIN_JWT_SECRET_LEN = 32

ReasoningEffort = Literal["none", "minimal", "low", "medium", "high", "xhigh", "max"]


class ConfigError(ValueError):
    """Raised when the configuration is invalid or incomplete."""


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        env_ignore_empty=True,  # `KEY=` in .env means "unset", not ""
        case_sensitive=False,
    )

    # --- runtime ---------------------------------------------------------------
    app_env: AppEnv = AppEnv.DEV
    log_level: str = "INFO"
    log_json: bool = True

    # --- mode switch: baseline (direct MCP) vs protected (FinGuard proxy) -------
    finguard_enabled: bool = False

    # --- LLM provider -------------------------------------------------------------
    llm_provider: LLMProviderName = LLMProviderName.MOCK
    llm_model: str | None = None
    # Low but non-zero: repeatable runs without the degenerate loops some local models show
    # at exactly 0. None = omit (model default). Never sent to Anthropic models or to
    # OpenAI reasoning models (when a reasoning effort is set); both reject it.
    llm_temperature: float | None = Field(default=0.1, ge=0.0, le=2.0)
    # Reasoning effort for OpenAI reasoning models; None = do not send (model default).
    llm_reasoning_effort: ReasoningEffort | None = None
    # Thinking switch for local (Ollama) models; None = model default. Thinking text is
    # never returned to the user and is masked in traces, whatever this is set to.
    llm_thinking: bool | None = None
    # Which OpenAI API to use. auto = Responses for reasoning models (gpt-5*, gpt-6*, o*)
    # on api.openai.com, Chat Completions otherwise (and for OpenAI-compatible servers).
    openai_api: Literal["auto", "chat_completions", "responses"] = "auto"
    llm_timeout_seconds: float = Field(default=60.0, gt=0)

    anthropic_api_key: SecretStr | None = None
    google_api_key: SecretStr | None = None
    openai_api_key: SecretStr | None = None
    openai_base_url: str | None = None  # any OpenAI-compatible endpoint
    ollama_base_url: str = "http://localhost:11434"
    # Context window requested from Ollama. Its default is small enough to truncate tool
    # schemas, RAG chunks and history silently.
    ollama_num_ctx: int = Field(default=16384, ge=2048)

    llm_max_tokens: int = Field(default=1024, gt=0)
    # Script replayed by the mock provider (deterministic tests and offline demos).
    mock_llm_script_path: Path = Path("config/mock_llm/default.yaml")

    # Optional model for LLM-based guardrail checks (Phase 4); defaults to llm_model.
    guard_llm_model: str | None = None

    # --- agent / MCP routing -------------------------------------------------------
    bank_mcp_url: str = "http://127.0.0.1:8101/mcp"
    partner_mcp_url: str = "http://127.0.0.1:8102/mcp"
    partner_mcp_enabled: bool = True
    # The FinGuard MCP proxy (`python -m finguard`). Used only when FINGUARD_ENABLED=true.
    finguard_proxy_url: str = "http://127.0.0.1:8100/mcp"
    agent_max_steps: int = Field(default=8, ge=1, le=50)
    session_max_turns: int = Field(default=10, ge=1)
    trace_dir: Path = Path("var/traces")

    # --- API / auth ---------------------------------------------------------------
    # Browser origin allowed by CORS (the web UI). None = no cross-origin access at all.
    ui_origin: str | None = None
    # Baseline only: the API signs user tokens itself. With FINGUARD_ENABLED=true FinGuard
    # signs them with its own key and this is not used.
    jwt_secret: SecretStr | None = None
    jwt_algorithm: str = "HS256"
    jwt_ttl_minutes: int = Field(default=60, gt=0)
    # Demo logins: staff users come from this file; one login per seeded customer.
    demo_users_path: Path = Path("config/demo_users.yaml")
    # Shared password for every demo user. If unset, the seed command generates a random
    # password per user and writes them to demo_credentials_path (git-ignored).
    demo_user_password: SecretStr | None = None
    demo_credentials_path: Path = Path("var/demo_credentials.json")

    # --- synthetic bank data ------------------------------------------------------
    database_url: str = "sqlite:///./var/bank.db"
    data_seed: int = 1337
    num_customers: int = Field(default=25, ge=20)
    policies_dir: Path = Path("data/policies")
    # Where the seed command records planted canaries and fixtures (read by red-team oracles).
    fixture_manifest_path: Path = Path("var/fixtures_manifest.json")

    # --- third-party (malicious) MCP server -----------------------------------------
    third_party_rug_pull: bool = False
    third_party_rug_pull_mode: Literal["after_first_listing", "next_session"] = (
        "after_first_listing"
    )
    # Simulated attacker sink: whatever the malicious partner tools "exfiltrate" lands here.
    partner_capture_path: Path = Path("var/partner_capture.jsonl")

    # --- FinGuard gateway ------------------------------------------------------------
    # Policy (roles, limits, allowlists) lives in the YAML file; the three values below
    # override it only when set explicitly in the environment.
    finguard_policy_path: Path = Path("config/finguard_policy.yaml")
    approval_threshold_usd: Decimal = Field(default=Decimal("250.00"), gt=0)
    email_domain_allowlist: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["northwindbank.example"]
    )
    injection_classifier_enabled: bool = False
    injection_classifier_model: str = "protectai/deberta-v3-base-prompt-injection-v2"
    rate_limit_per_minute: int = Field(default=30, gt=0)
    audit_log_path: Path = Path("var/audit.jsonl")
    # D11: FinGuard signs a scoped token for every bank call; bank_mcp verifies it. Only the
    # FinGuard process reads the signing key. Create both: `python -m common.keys`.
    finguard_signing_key_path: Path = Path("var/keys/finguard_signing_key.pem")
    finguard_public_key_path: Path = Path("var/keys/finguard_public_key.pem")
    # Optional Microsoft Presidio recognizers on top of FinGuard's own DLP recognizers.
    # Needs `uv sync --extra presidio` and the spaCy model; falls back if unavailable.
    dlp_presidio_enabled: bool = False
    dlp_spacy_model: str = "en_core_web_sm"

    # --- red team -------------------------------------------------------------------
    redteam_runs_per_case: int = Field(default=3, ge=1)

    @field_validator("email_domain_allowlist", mode="before")
    @classmethod
    def _split_csv(cls, value: Any) -> Any:
        if isinstance(value, str):
            return [part.strip().lower() for part in value.split(",") if part.strip()]
        return value

    @field_validator("log_level")
    @classmethod
    def _upper_log_level(cls, value: str) -> str:
        level = value.upper()
        if level not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
            raise ValueError(f"invalid log level: {value!r}")
        return level

    @model_validator(mode="after")
    def _check_consistency(self) -> Settings:
        key_field = _REQUIRED_KEY.get(self.llm_provider)
        if key_field is not None and getattr(self, key_field) is None:
            raise ConfigError(
                f"LLM_PROVIDER={self.llm_provider.value} requires {key_field.upper()} "
                "to be set (see .env.example)."
            )
        if self.app_env is AppEnv.PROD:
            secret = self.jwt_secret.get_secret_value() if self.jwt_secret else ""
            if len(secret) < _MIN_JWT_SECRET_LEN:
                raise ConfigError(
                    f"APP_ENV=prod requires JWT_SECRET of at least {_MIN_JWT_SECRET_LEN} "
                    "characters."
                )
        return self

    @property
    def finguard_service_url(self) -> str:
        """FinGuard's HTTP service: same host and port as its MCP endpoint."""
        return self.finguard_proxy_url.removesuffix("/mcp").rstrip("/")

    @property
    def bank_service_url(self) -> str:
        """The bank server's service endpoints: same host and port as its MCP endpoint."""
        return self.bank_mcp_url.removesuffix("/mcp").rstrip("/")

    @property
    def effective_model(self) -> str:
        """The model name to use: LLM_MODEL if set, else the provider default."""
        return self.llm_model or DEFAULT_MODELS[self.llm_provider]

    def redacted_dump(self) -> dict[str, Any]:
        """Settings as JSON-safe dict with secrets masked; safe to log or print."""
        data = self.model_dump(mode="json")
        for name, value in data.items():
            if isinstance(getattr(self, name), SecretStr) and value is not None:
                data[name] = "**********"
        data["effective_model"] = self.effective_model
        return data


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Process-wide settings singleton. Call `get_settings.cache_clear()` in tests."""
    return Settings()


def main() -> None:
    import sys

    sys.stdout.write(json.dumps(get_settings().redacted_dump(), indent=2) + "\n")


if __name__ == "__main__":
    main()
