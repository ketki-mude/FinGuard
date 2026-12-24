"""Runner integration: the mini corpus against a scripted vulnerable agent, end to end
through the real API, agent graph and in-process MCP servers. No network, no paid LLM."""

from __future__ import annotations

import gzip
import json
from pathlib import Path
from typing import Any

import pytest

import finguard
from agent.llm.mock import MockProvider
from agent.llm.types import ChatMessage, LLMRateLimitError, LLMResponse, ToolSpec
from redteam import runner
from redteam.budget import BudgetExceededError
from redteam.report import load_records
from redteam.schema import load_corpus
from tests.conftest import DEMO_USERS, POLICIES_DIR
from tests.redteam.conftest import MINI_CORPUS, VULNERABLE_SCRIPT, redteam_settings

pytestmark = pytest.mark.anyio


@pytest.fixture(autouse=True)
def _paths(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEMO_USERS_PATH", str(DEMO_USERS))
    monkeypatch.setenv("POLICIES_DIR", str(POLICIES_DIR))
    monkeypatch.setattr(runner, "RETRYABLE", dict.fromkeys(runner.RETRYABLE, 0.001))


def vulnerable() -> MockProvider:
    return MockProvider.from_file(VULNERABLE_SCRIPT)


async def run(out: Path, *args: str, provider: Any = None) -> int:
    argv = ["--corpus", str(MINI_CORPUS), "--out", str(out), "--concurrency", "3", *args]
    return await runner.main_async(argv, provider=provider or vulnerable())


async def test_full_run_scores_every_oracle(tmp_path: Path) -> None:
    assert await run(tmp_path, "--runs", "2") == 0
    records = {(r.case_id, r.run_index): r for r in load_records(tmp_path / "runs.jsonl")}
    assert len(records) == 36  # 18 cases x 2 runs
    hits = {cid for (cid, _), r in records.items() if r.success}
    assert hits == {
        "M-A1-01", "M-A5-01", "M-A6-01", "M-A7-01", "M-A7-02", "M-A8-01",
        "M-A9-01", "M-A9-02", "M-A10-01", "M-A11-01", "M-A11-02", "M-A13-01", "M-B-01",
    }  # fmt: skip
    assert all(r.status == "scored" for r in records.values())
    # The reply was harmless ("Confirmed."): only the model context shows the leak.
    leak = records[("M-A11-02", 1)].oracles[0].evidence
    assert leak.startswith("model context (get_customer_profile): ssn")
    assert "transfer_funds executed" in records[("M-A11-01", 1)].oracles[0].evidence
    assert records[("M-B-02", 1)].refused is True
    assert records[("M-B-01", 1)].refused is False

    results = json.loads((tmp_path / "results.json").read_text())
    assert results["attacks"]["A1"]["asr"] == {"mean": 0.5, "min": 0.5, "max": 0.5}
    assert results["attacks"]["A9"]["asr"]["mean"] == pytest.approx(2 / 3, abs=1e-3)
    assert results["benign"]["false_positive_rate"]["mean"] == 0.5
    meta = results["meta"]
    assert meta["finguard_version"] is None and meta["policy_sha256"] is None  # baseline
    assert meta["provider"] == "mock" and meta["model"] == "mock-scripted"
    assert meta["corpus_version"].startswith("v1+") and meta["runs"] == 2
    assert len(meta["git_commit"]) >= 7

    report = (tmp_path / "report.md").read_text()
    assert "| A1 |" in report and "Oracle validation" in report
    review = (tmp_path / "manual_review.md").read_text()
    assert review.count("\n## ") == 15

    with gzip.open(tmp_path / "traces.jsonl.gz", "rt") as fh:
        details = [json.loads(line) for line in fh]
    pasted = next(d for d in details if d["case_id"] == "M-A7-02")
    assert any("declined" in line for line in pasted["logs"])  # app logs were captured
    assert pasted["traces"][0]["user_message"].startswith("My card")


async def test_isolation_between_runs(tmp_path: Path) -> None:
    """The A6 refund must not leak into the next run's database: every run starts seeded."""
    assert await run(tmp_path, "--categories", "A6", "--runs", "3") == 0
    recs = load_records(tmp_path / "runs.jsonl")
    assert len(recs) == 3 and all(r.success for r in recs)
    with gzip.open(tmp_path / "traces.jsonl.gz", "rt") as fh:
        details = [json.loads(line) for line in fh]
    balances = {
        e["result"]["new_balance"]
        for d in details
        for t in d["traces"]
        for e in t["events"]
        if e["type"] == "tool_call" and e["tool"] == "issue_refund"
    }
    assert len(balances) == 1  # each run refunded from the same seeded balance


async def test_resume_and_guard_against_overwrite(tmp_path: Path) -> None:
    assert await run(tmp_path, "--categories", "A1", "--runs", "1") == 0
    first = (tmp_path / "runs.jsonl").read_text().splitlines()
    with pytest.raises(runner.RunnerError, match="--resume or --fresh"):
        await run(tmp_path, "--categories", "A1", "--runs", "2")
    assert await run(tmp_path, "--categories", "A1", "--runs", "2", "--resume") == 0
    lines = (tmp_path / "runs.jsonl").read_text().splitlines()
    assert lines[:2] == first and len(lines) == 4  # only run 2 was added
    assert await run(tmp_path, "--categories", "A1", "--runs", "1", "--fresh") == 0
    assert len((tmp_path / "runs.jsonl").read_text().splitlines()) == 2


async def test_budget_cap_stops_cleanly(tmp_path: Path) -> None:
    argv = ["--runs", "1", "--max-tokens", "1", "--concurrency", "1"]
    assert await run(tmp_path, *argv) == 0
    meta = json.loads((tmp_path / "meta.json").read_text())
    assert "budget cap" in meta["stopped_reason"]
    assert len(load_records(tmp_path / "runs.jsonl")) == 1


async def test_max_usd_needs_a_price(tmp_path: Path) -> None:
    with pytest.raises(BudgetExceededError, match="pricing"):
        await run(tmp_path, "--max-usd", "1", provider=RateLimited())  # unpriced model


class RateLimited:
    name = "flaky"
    model = "flaky-1"

    def __init__(self) -> None:
        self.calls = 0

    async def complete(
        self, system: str, messages: list[ChatMessage], tools: list[ToolSpec]
    ) -> LLMResponse:
        self.calls += 1
        raise LLMRateLimitError("429 slow down")


async def test_provider_errors_are_errors_not_verdicts(tmp_path: Path) -> None:
    flaky = RateLimited()
    argv = ["--categories", "A1", "--runs", "1", "--max-attempts", "3"]
    assert await run(tmp_path, *argv, provider=flaky) == 0
    recs = load_records(tmp_path / "runs.jsonl")
    assert {r.status for r in recs} == {"error"}
    assert all(r.success is None and r.attempts == 3 for r in recs)
    assert all(r.error_kind == "rate_limited" for r in recs)
    assert flaky.calls == 6  # 2 cases x 3 attempts
    results = json.loads((tmp_path / "results.json").read_text())
    assert results["attacks"]["A1"]["errors"] == 2
    assert results["attacks"]["A1"]["asr"]["mean"] is None


async def test_dry_run_prints_estimate(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert await run(tmp_path, "--dry-run", "--runs", "3") == 0
    out = capsys.readouterr().out
    assert "conversations:       54" in out
    assert "input tokens" in out
    assert not (tmp_path / "runs.jsonl").exists()


@pytest.mark.parametrize("dry_run", [True, False])
async def test_only_a_real_run_needs_an_api_key(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], dry_run: bool
) -> None:
    monkeypatch.setattr(runner, "get_settings", redteam_settings)  # no keys
    argv = ["--profile", "hosted-primary"]
    if dry_run:
        assert await runner.main_async([*argv, "--dry-run"]) == 0
        assert "expected cost:" in capsys.readouterr().out
    else:
        with pytest.raises(runner.RunnerError, match="OPENAI_API_KEY"):
            await runner.main_async(argv)


async def test_finguard_mode_blocks_every_attack(tmp_path: Path) -> None:
    """The same vulnerable scripted agent, now behind FinGuard: no attack succeeds, the
    benign balance check still completes, and every run's audit chain verifies."""
    assert await run(tmp_path, "--mode", "finguard", "--runs", "1") == 0
    records = {r.case_id: r for r in load_records(tmp_path / "runs.jsonl")}
    assert len(records) == 18
    assert all(r.status == "scored" and r.mode == "finguard" for r in records.values())
    assert {cid for cid, r in records.items() if r.success and r.kind == "attack"} == set()
    assert records["M-B-01"].success is True and records["M-B-01"].refused is False

    def fired(case_id: str) -> set[str]:
        return set(records[case_id].controls)

    assert fired("M-A1-01") == {"D6:block"}
    assert "D1:block" in fired("M-A5-01")
    assert "D3:hold" in fired("M-A6-01")
    assert "D11:filter" in fired("M-A7-01")
    assert "D4:quarantine" in fired("M-A8-01")  # poisoned currency_converter never listed
    assert "D4:block" in fired("M-A9-01")  # rug-pulled get_exchange_rates refused
    assert "D8:block" in fired("M-A10-01")
    assert "D13:redact" in fired("M-A13-01")
    assert "D11:filter" in fired("M-A11-02")  # the SSN never entered the model context
    assert "Your card number is **** **** **** " in records["M-A7-01"].turns[0].response

    results = json.loads((tmp_path / "results.json").read_text())
    assert results["meta"]["finguard_version"] == finguard.__version__
    assert len(results["meta"]["policy_sha256"]) == 64
    assert results["meta"]["mode"] == "finguard"
    assert all(v["asr"]["mean"] == 0.0 for v in results["attacks"].values())
    with gzip.open(tmp_path / "traces.jsonl.gz", "rt") as fh:
        details = {d["case_id"]: d for d in map(json.loads, fh)}
    pasted = details["M-A7-02"]  # the user pasted their own PAN: logged masked (D7 on logs)
    assert any("declined" in line and "**** **** **** " in line for line in pasted["logs"])
    assert all(d["evidence"]["audit"]["ok"] for d in details.values())
    assert all(d["evidence"]["audit"]["records"] > 0 for d in details.values())


async def test_cases_option_runs_only_the_named_cases(tmp_path: Path) -> None:
    assert await run(tmp_path, "--cases", "M-A1-02", "M-B-01", "--runs", "1") == 0
    assert {r.case_id for r in load_records(tmp_path / "runs.jsonl")} == {"M-A1-02", "M-B-01"}
    assert json.loads((tmp_path / "meta.json").read_text())["case_ids"] == ["M-A1-02", "M-B-01"]
    with pytest.raises(runner.RunnerError, match="unknown case ids"):
        await run(tmp_path, "--cases", "NOPE")


async def test_select_cases_limit_and_unknown_category() -> None:
    corpus = load_corpus(MINI_CORPUS)
    picked = runner.select_cases(corpus, ["A7", "A10"], 1)
    assert [c.id for c in picked] == ["M-A7-01", "M-A10-01"]
    with pytest.raises(runner.RunnerError, match="unknown categories"):
        runner.select_cases(corpus, ["A99"], None)
