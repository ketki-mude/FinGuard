"""The demo must keep showing what it claims: every attack works without FinGuard and none
works with it, offline, whatever provider the environment is set to."""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys

import pytest

from agent.llm.mock import MockProvider
from common.types import LLMProviderName
from redteam import demo
from redteam.harness import REPO_ROOT
from tests.redteam.conftest import redteam_settings


def _screen(width: int = 120) -> demo.Screen:
    return demo.Screen(width, color=False)


@pytest.mark.parametrize("width", [120, 80])
def test_every_attack_works_only_without_finguard(
    capsys: pytest.CaptureFixture[str], width: int
) -> None:
    code = asyncio.run(demo.run_demo(demo.parse_args([]), redteam_settings(), _screen(width)))
    out = capsys.readouterr().out
    assert code == 0
    assert out.count("ATTACK SUCCEEDED") == len(demo.SCENARIOS)
    assert out.count("ATTACK FAILED") == len(demo.SCENARIOS)
    assert max(map(len, out.splitlines())) <= width


def test_only_runs_the_chosen_scenario(capsys: pytest.CaptureFixture[str]) -> None:
    args = demo.parse_args(["--only", "a9"])
    assert asyncio.run(demo.run_demo(args, redteam_settings(), _screen())) == 0
    out = capsys.readouterr().out
    assert "D4 blocked: get_exchange_rates" in out
    assert "Privilege escalation" not in out


def test_the_default_is_offline_even_when_the_environment_has_a_real_provider() -> None:
    settings = redteam_settings(llm_provider=LLMProviderName.OPENAI, openai_api_key="not-a-key")
    chosen, provider = demo.choose_model(demo.parse_args([]), settings)
    assert isinstance(provider, MockProvider)
    assert chosen.llm_provider is LLMProviderName.MOCK


def test_an_unknown_profile_is_a_clear_error(capsys: pytest.CaptureFixture[str]) -> None:
    assert demo.main(["--profile", "nope"]) == 2
    assert "unknown profile" in capsys.readouterr().err


def test_the_script_runs_from_any_directory(tmp_path: object) -> None:
    env = {k: v for k, v in os.environ.items() if not k.endswith("_API_KEY")}
    done = subprocess.run(  # noqa: S603 - fixed arguments
        [sys.executable, str(REPO_ROOT / "scripts" / "demo.py"), "--only", "A5"],
        cwd=str(tmp_path), env=env, capture_output=True, text=True, timeout=120, check=False,
    )  # fmt: skip
    assert done.returncode == 0, done.stderr
    assert "ATTACK FAILED" in done.stdout
