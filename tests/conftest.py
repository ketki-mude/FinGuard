from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest

from bank_data.db import SessionFactory, make_engine, make_session_factory
from bank_data.manifest import FixtureManifest, load_manifest
from bank_data.seed import seed_database
from bank_data.users import load_staff
from bank_mcp.rag import PolicyIndex
from common.config import Settings, get_settings

REPO_ROOT = Path(__file__).resolve().parent.parent
POLICIES_DIR = REPO_ROOT / "data" / "policies"
DEMO_USERS = REPO_ROOT / "config" / "demo_users.yaml"
MOCK_SCRIPT = REPO_ROOT / "config" / "mock_llm" / "default.yaml"
TEST_PASSWORD = "test-password"
TEST_SEED = 1337
TEST_CUSTOMERS = 20


@pytest.fixture(autouse=True)
def _isolated_env(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Keep tests independent of the developer's shell environment and `.env` file."""
    for name in Settings.model_fields:
        monkeypatch.delenv(name.upper(), raising=False)
    monkeypatch.setenv("LLM_PROVIDER", "mock")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@dataclass
class SeededBank:
    database_url: str
    sessions: SessionFactory
    manifest: FixtureManifest
    manifest_path: Path


@pytest.fixture
def seeded_bank(tmp_path: Path) -> Iterator[SeededBank]:
    """A freshly seeded SQLite bank in a temp dir, plus its fixture manifest."""
    url = f"sqlite:///{tmp_path / 'bank.db'}"
    manifest_path = tmp_path / "fixtures_manifest.json"
    seed_database(
        url,
        manifest_path,
        seed=TEST_SEED,
        num_customers=TEST_CUSTOMERS,
        reset=True,
        staff=load_staff(DEMO_USERS),
        demo_password=TEST_PASSWORD,
        password_cost=2**8,  # fast hashing for tests only
    )
    engine = make_engine(url)
    yield SeededBank(url, make_session_factory(engine), load_manifest(manifest_path), manifest_path)
    engine.dispose()


@pytest.fixture(scope="session")
def policy_index() -> PolicyIndex:
    return PolicyIndex.from_directory(POLICIES_DIR)
