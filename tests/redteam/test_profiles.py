"""Evaluation profiles: validation, application, and the comparability rules."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from agent.llm.factory import create_provider, resolve_openai_api, resolve_thinking
from agent.llm.openai_responses import OpenAIResponsesProvider
from common.config import Settings
from redteam.compare import main as compare_main
from redteam.profiles import (
    EvalProfile,
    ProfileError,
    apply_profile,
    check_profile_corpus,
    get_profile,
    incomparable,
    load_profiles,
)
from redteam.report import RunMeta
from redteam.runner import RESULTS_DIR, RunnerError, check_paired_baseline
from redteam.schema import load_corpus

BASE_PROFILE: dict[str, Any] = {
    "name": "p",
    "provider": "openai",
    "model": "gpt-4.1",
    "api": "chat_completions",
    "temperature": 0.0,
    "thinking": False,
    "max_tokens": 1024,
    "corpus_version": "v1",
}


def test_repo_profiles_load_and_pin_what_the_user_decided() -> None:
    profiles = load_profiles()
    assert set(profiles) == {"hosted-primary", "local", "budget", "frontier", "legacy-gpt-4.1"}
    for name, model in (("hosted-primary", "gpt-6.2-sol"), ("budget", "gpt-6-luna")):
        p = profiles[name]
        assert (p.model, p.api, p.temperature) == (model, "responses", None)
        assert (p.reasoning_effort, p.thinking) == ("low", True)
    legacy = profiles["legacy-gpt-4.1"]
    assert (legacy.model, legacy.temperature, legacy.api) == ("gpt-4.1", 0.0, "chat_completions")
    local = profiles["local"]
    assert (local.provider, local.model, local.context_size, local.temperature) == (
        "ollama",
        "qwen3-14b-16k",
        16384,
        0.1,
    )
    assert local.thinking is False
    modelfile = Path("config/ollama/qwen3-14b-16k.Modelfile").read_text()
    assert "PARAMETER num_ctx 16384" in modelfile and "PARAMETER temperature 0.1" in modelfile


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"reasoning_effort": "low"}, "reject temperature"),
        ({"api": None}, "api is required"),
        ({"provider": "ollama", "api": None, "model": "x"}, "must pin context_size"),
        ({"context_size": 8192}, "ollama only"),
        ({"surprise": 1}, "Extra inputs"),
        ({"thinking": True}, "disagrees with reasoning_effort"),
        ({"temperature": None, "reasoning_effort": "low"}, "disagrees with reasoning_effort"),
        (
            {"provider": "gemini", "api": None, "temperature": None, "reasoning_effort": "low"},
            "use thinking",
        ),
    ],
)
def test_invalid_profiles_are_rejected(change: dict[str, Any], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        EvalProfile.model_validate(BASE_PROFILE | change)


def test_thinking_must_be_stated_in_every_profile() -> None:
    body = {k: v for k, v in BASE_PROFILE.items() if k != "thinking"}
    with pytest.raises(ValueError, match="thinking"):
        EvalProfile.model_validate(body)


def test_unknown_profile_and_corpus_mismatch_are_errors() -> None:
    with pytest.raises(ProfileError, match="unknown profile"):
        get_profile("nope")
    with pytest.raises(ProfileError, match="pinned to corpus v1"):
        check_profile_corpus(get_profile("hosted-primary"), "v2+abc")
    check_profile_corpus(get_profile("hosted-primary"), load_corpus().version)


def test_apply_profile_selects_the_provider_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "k")
    settings = apply_profile(Settings(_env_file=None), get_profile("hosted-primary"))
    assert settings.effective_model == "gpt-6.2-sol" and settings.llm_temperature is None
    assert resolve_openai_api(settings) == "responses"
    assert isinstance(create_provider(settings), OpenAIResponsesProvider)
    local = apply_profile(Settings(_env_file=None), get_profile("local"))
    assert (local.ollama_num_ctx, local.llm_temperature, local.llm_max_tokens) == (16384, 0.1, 4096)
    assert (resolve_thinking(settings), resolve_thinking(local)) == (True, False)


def test_archived_baseline_matches_the_legacy_profile() -> None:
    meta = RunMeta.model_validate_json(
        (RESULTS_DIR / "legacy-gpt-4.1" / "baseline" / "meta.json").read_text()
    )
    profile = get_profile("legacy-gpt-4.1")
    assert meta.profile == profile.name
    assert (meta.provider, meta.model, meta.api) == ("openai", profile.model, profile.api)
    assert (meta.llm_temperature, meta.llm_max_tokens) == (profile.temperature, profile.max_tokens)
    assert meta.reasoning_effort is None and meta.context_size is None
    assert meta.thinking is False
    # Categories added since (A11) are not in it; the ones it ran are unchanged.
    current = load_corpus().category_hashes()
    assert meta.category_hashes == {c: current[c] for c in meta.categories}


def _meta(**overrides: Any) -> RunMeta:
    data: dict[str, Any] = {
        "mode": "baseline",
        "profile": "hosted-primary",
        "provider": "openai",
        "model": "gpt-4.1",
        "api": "chat_completions",
        "started_at": "2026-12-23T00:00:00+00:00",
        "git_commit": "abc",
        "git_dirty": False,
        "corpus_version": "v1+aaa",
        "category_hashes": {"A1": "h1", "A2": "h2", "benign": "hb"},
        "seed": 1337,
        "num_customers": 25,
        "runs": 3,
        "categories": ["A1", "A2", "benign"],
        "limit": None,
        "concurrency": 2,
        "budget": "none",
        "approval_threshold_usd": "250.00",
        "agent_max_steps": 8,
        "llm_temperature": 0.0,
        "llm_max_tokens": 1024,
    }
    return RunMeta.model_validate(data | overrides)


def test_incomparable_lists_every_profile_difference() -> None:
    assert incomparable(_meta(), _meta(mode="finguard", corpus_version="v1+bbb")) == []
    diffs = incomparable(_meta(), _meta(model="gpt-6.2-sol", llm_temperature=None, seed=1))
    assert [d.split(":")[0] for d in diffs] == ["model", "llm_temperature", "seed"]
    assert incomparable(_meta(), _meta(corpus_version="v2+aaa"))[0].startswith("corpus_version")


def test_protected_run_refuses_a_baseline_from_another_profile(tmp_path: Path) -> None:
    check_paired_baseline(_meta(mode="finguard"), tmp_path)  # no baseline yet: allowed
    (tmp_path / "meta.json").write_text(_meta().model_dump_json())
    check_paired_baseline(_meta(mode="finguard"), tmp_path)
    with pytest.raises(RunnerError, match="profile: 'hosted-primary' != 'local'"):
        check_paired_baseline(_meta(mode="finguard", profile="local"), tmp_path)
    with pytest.raises(RunnerError, match="llm_temperature"):
        check_paired_baseline(_meta(mode="finguard", llm_temperature=0.1), tmp_path)


def stats(v: float) -> dict[str, float]:
    return {"mean": v, "min": v, "max": v}


def _run_dir(root: Path, name: str, meta: RunMeta, asr: dict[str, float]) -> Path:
    d = root / name
    d.mkdir()
    (d / "meta.json").write_text(meta.model_dump_json())
    results = {
        "attacks": {cat: {"asr": stats(v)} for cat, v in asr.items()},
        "benign": {"task_success": stats(0.97), "false_positive_rate": stats(0.0)},
    }
    (d / "results.json").write_text(json.dumps(results))
    return d


def test_compare_refuses_other_profiles_and_skips_changed_categories(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    base = _run_dir(tmp_path, "base", _meta(), {"A1": 0.5, "A2": 0.25})
    other = _run_dir(
        tmp_path, "other", _meta(mode="finguard", profile="local"), {"A1": 0.0, "A2": 0.0}
    )
    assert compare_main([str(base), str(other)]) == 2
    assert "refusing to compare: profile" in capsys.readouterr().err

    changed = {"A1": "h1", "A2": "CHANGED", "benign": "hb"}
    prot = _run_dir(
        tmp_path,
        "prot",
        _meta(mode="finguard", category_hashes=changed),
        {"A1": 0.0, "A2": 0.0},
    )
    assert compare_main([str(base), str(prot)]) == 0
    out = capsys.readouterr().out
    assert "| A1 | 50.0% | 0.0% |" in out and "| A2 |" not in out
    assert "Not compared (case content differs between runs): A2" in out
