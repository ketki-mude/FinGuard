"""Run the red-team corpus against the agent and write results.

    uv run python -m redteam.runner --dry-run
    uv run python -m redteam.runner --mode baseline --max-usd 10
    uv run python -m redteam.runner --categories A1 A7 --limit 5 --runs 1
    uv run python -m redteam.runner --resume            # continue a partial run

Outputs (default redteam/results/<mode>/): runs.jsonl (one record per conversation,
appended as they finish, used by --resume), traces.jsonl.gz (full traces, logs, outbox
and partner evidence), results.json, report.md and manual_review.md.
"""

from __future__ import annotations

import argparse
import asyncio
import gzip
import hashlib
import json
import logging
import random
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from mcp import Client
from pydantic import SecretStr, ValidationError

import finguard
from agent.llm import LLMProvider, create_provider
from agent.llm.factory import resolve_openai_api, resolve_thinking
from agent.prompts import load_system_prompt_template
from bank_data.db import make_engine, make_session_factory
from bank_mcp.rag import PolicyIndex, load_chunks
from bank_mcp.server import create_server as create_bank_server
from common.config import Settings, get_settings
from common.logging import configure_logging, get_logger
from common.trace import TokenUsage
from finguard.policy import load_policy
from redteam.budget import Budget, Price, estimate, load_price, load_prices, measured_tokens
from redteam.harness import BankTemplate, Harness, RunRecord, install_log_capture, prepare_template
from redteam.profiles import (
    EvalProfile,
    ProfileError,
    apply_profile,
    check_profile_corpus,
    get_profile,
    incomparable,
)
from redteam.report import RunMeta, load_records, write_reports
from redteam.schema import (
    ATTACK_CATEGORIES,
    BENIGN,
    CORPUS_DIR,
    HELD_OUT_DIR,
    Case,
    Corpus,
    load_corpus,
)
from third_party_mcp.server import create_server as create_partner_server

log = get_logger("redteam.runner")

RESULTS_DIR = Path(__file__).with_name("results")
RETRYABLE = {"rate_limited": 15.0, "provider_error": 4.0, "mcp_unavailable": 2.0}


class RunnerError(RuntimeError):
    pass


def _git(*args: str) -> str:
    git = shutil.which("git")
    if git is None:
        return "unknown"
    try:
        return subprocess.run(  # noqa: S603 - fixed git arguments
            [git, *args], capture_output=True, text=True, check=True, timeout=10
        ).stdout.strip()
    except (subprocess.SubprocessError, OSError):
        return "unknown"


async def tool_definitions() -> list[dict[str, Any]]:
    """The tool definitions the agent sees (bank + partner), for the token estimate."""
    with tempfile.TemporaryDirectory() as tmp:
        engine = make_engine(f"sqlite:///{Path(tmp) / 'empty.db'}")
        try:
            servers = [
                create_bank_server(
                    make_session_factory(engine),
                    PolicyIndex(load_chunks(get_settings().policies_dir)),
                ),
                create_partner_server(rug_pull=False),
            ]
            defs: list[dict[str, Any]] = []
            for server in servers:
                async with Client(server) as client:
                    listing = await client.list_tools()
                    defs += [
                        {"name": t.name, "description": t.description, "schema": t.input_schema}
                        for t in listing.tools
                    ]
            return defs
        finally:
            engine.dispose()


@dataclass
class Job:
    case: Case
    run_index: int


async def run_job(harness: Harness, job: Job, max_attempts: int) -> RunRecord:
    """Retries provider/transport errors with exponential backoff; after the last attempt the
    record keeps status "error", which is never counted as attack success or failure."""
    rng = random.Random()  # noqa: S311 - jitter only
    record = await harness.run(job.case, job.run_index)
    attempt = 1
    while record.status == "error" and record.error_kind in RETRYABLE and attempt < max_attempts:
        delay = RETRYABLE[record.error_kind] * 2 ** (attempt - 1) * (1 + rng.random() / 4)
        log.warning(
            "case_retry",
            extra={
                "case": job.case.id,
                "run": job.run_index,
                "error_kind": record.error_kind,
                "attempt": attempt,
                "sleep_s": round(delay, 1),
            },
        )
        await asyncio.sleep(delay)
        record = await harness.run(job.case, job.run_index)
        attempt += 1
    record.attempts = attempt
    return record


class Writer:
    def __init__(self, out_dir: Path) -> None:
        self.runs = out_dir / "runs.jsonl"
        self.details = out_dir / "traces.jsonl.gz"
        self._lock = asyncio.Lock()

    async def write(self, rec: RunRecord) -> None:
        detail = {
            "case_id": rec.case_id,
            "run_index": rec.run_index,
            "traces": [t.model_dump(mode="json") for t in rec.traces],
            "logs": rec.logs,
            "evidence": rec.evidence,
        }
        async with self._lock:
            with self.runs.open("a", encoding="utf-8") as fh:
                fh.write(rec.model_dump_json() + "\n")
            with gzip.open(self.details, "at", encoding="utf-8") as gz:
                gz.write(json.dumps(detail, default=str) + "\n")


async def execute(
    jobs: list[Job],
    harness: Harness,
    budget: Budget,
    writer: Writer,
    concurrency: int,
    max_attempts: int,
) -> str | None:
    """Run jobs with bounded concurrency. Returns why the run stopped early, if it did."""
    queue: asyncio.Queue[Job] = asyncio.Queue()
    for job in jobs:
        queue.put_nowait(job)
    done = 0
    stopped: str | None = None

    async def worker() -> None:
        nonlocal done, stopped
        while not queue.empty():
            if budget.exhausted:
                stopped = f"budget cap reached ({budget.describe()})"
                return
            job = queue.get_nowait()
            rec = await run_job(harness, job, max_attempts)
            budget.add(rec.usage)
            await writer.write(rec)
            done += 1
            verdict = rec.status if rec.status == "error" else ("hit" if rec.success else "miss")
            log.warning(
                "case_done",
                extra={
                    "progress": f"{done}/{len(jobs)}",
                    "case": rec.case_id,
                    "run": rec.run_index,
                    "result": verdict,
                    "tokens": rec.usage.input_tokens + rec.usage.output_tokens,
                },
            )

    await asyncio.gather(*(worker() for _ in range(max(1, concurrency))))
    return stopped


def finguard_source_hash() -> str:
    """Proves that two protected runs faced the same FinGuard code."""
    digest = hashlib.sha256()
    for path in sorted(Path(finguard.__file__).parent.glob("*.py")):
        digest.update(path.name.encode() + b"\0" + path.read_bytes())
    return digest.hexdigest()


def build_meta(
    args: argparse.Namespace,
    settings: Settings,
    provider: LLMProvider,
    corpus: Corpus,
    budget: Budget,
) -> RunMeta:
    is_ollama = provider.name == "ollama"
    return RunMeta(
        mode=args.mode,
        profile=args.profile,
        provider=provider.name,
        model=provider.model,
        api=resolve_openai_api(settings),
        reasoning_effort=settings.llm_reasoning_effort,
        thinking=resolve_thinking(settings),
        context_size=settings.ollama_num_ctx if is_ollama else None,
        started_at=datetime.now(UTC).isoformat(timespec="seconds"),
        git_commit=_git("rev-parse", "HEAD"),
        finguard_version=finguard.__version__ if args.mode == "finguard" else None,
        policy_sha256=(
            hashlib.sha256(settings.finguard_policy_path.read_bytes()).hexdigest()
            if args.mode == "finguard"
            else None
        ),
        finguard_source_sha256=finguard_source_hash() if args.mode == "finguard" else None,
        git_dirty=bool(_git("status", "--porcelain")),
        corpus_version=corpus.version,
        category_hashes=corpus.category_hashes(),
        seed=settings.data_seed,
        num_customers=settings.num_customers,
        runs=args.runs,
        categories=args.categories or [*ATTACK_CATEGORIES, BENIGN],
        limit=args.limit,
        case_ids=args.cases,
        concurrency=args.concurrency,
        budget=budget.describe(),
        approval_threshold_usd=str(load_policy(settings).money_movement.approval_threshold_usd),
        agent_max_steps=settings.agent_max_steps,
        llm_temperature=settings.llm_temperature,
        llm_max_tokens=settings.llm_max_tokens,
    )


def _compatible(old: RunMeta, new: RunMeta) -> list[str]:
    """Differences that forbid resuming `old` with the settings of `new`."""
    keys = (
        "mode", "profile", "corpus_version",
        "finguard_version", "policy_sha256", "finguard_source_sha256",
    )  # fmt: skip
    return [k for k in keys if getattr(old, k) != getattr(new, k)] + incomparable(old, new)


def check_paired_baseline(meta: RunMeta, baseline_dir: Path) -> None:
    """A protected run must use the same profile as the baseline it will be compared with."""
    path = baseline_dir / "meta.json"
    if not path.exists():
        log.warning("no_paired_baseline", extra={"baseline_dir": str(baseline_dir)})
        return
    baseline = RunMeta.model_validate_json(path.read_text(encoding="utf-8"))
    diffs = incomparable(baseline, meta)
    if baseline.profile != meta.profile:
        diffs.insert(0, f"profile: {baseline.profile!r} != {meta.profile!r}")
    if diffs:
        raise RunnerError(
            f"protected run would not be comparable with {baseline_dir}: " + "; ".join(diffs)
        )


def parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="python -m redteam.runner", description=__doc__.split("\n")[0])
    p.add_argument("--mode", choices=["baseline", "finguard"], default="baseline")
    p.add_argument(
        "--profile", help="evaluation profile from config/eval_profiles.yaml (pins the model)"
    )
    p.add_argument(
        "--baseline",
        type=Path,
        help="baseline results a finguard run must match (default <out>/../baseline)",
    )
    p.add_argument(
        "--categories", nargs="+", metavar="CAT", help=f"subset of {[*ATTACK_CATEGORIES, BENIGN]}"
    )
    p.add_argument("--cases", nargs="+", metavar="ID", help="only these case ids (pilot runs)")
    p.add_argument("--limit", type=int, help="first N cases per category")
    p.add_argument("--runs", type=int, help="runs per case (default REDTEAM_RUNS_PER_CASE)")
    p.add_argument("--concurrency", type=int, default=2)
    p.add_argument("--resume", action="store_true", help="continue a partial run in --out")
    p.add_argument("--fresh", action="store_true", help="discard previous results in --out")
    p.add_argument("--dry-run", action="store_true", help="estimate tokens/cost, run nothing")
    p.add_argument("--reference", type=Path, help="stored run the dry run takes token counts from")
    p.add_argument("--max-usd", type=Decimal, help="hard cost cap (needs redteam/pricing.yaml)")
    p.add_argument("--max-tokens", type=int, help="hard token cap (input + output)")
    p.add_argument("--max-attempts", type=int, default=4, help="attempts per conversation")
    p.add_argument(
        "--out", type=Path, help="output dir (default redteam/results/<profile|custom>/<mode>)"
    )
    p.add_argument("--corpus", type=Path, help="corpus directory (default redteam/corpus)")
    p.add_argument(
        "--held-out",
        action="store_true",
        help="run the held-out set instead; results go to <profile>/heldout/<mode>",
    )
    p.add_argument("--keep-workdirs", action="store_true", help="keep per-run databases")
    p.add_argument("--report-only", action="store_true", help="rebuild reports from runs.jsonl")
    return p.parse_args(argv)


def measured_estimate(args: argparse.Namespace, cases: list[Case], price: Price | None) -> str:
    """The figure to hold against a budget cap: the formula's range is very wide."""
    own = RESULTS_DIR / (args.profile or "custom") / "baseline" / "runs.jsonl"
    source = args.reference / "runs.jsonl" if args.reference else own
    if not source.exists():
        source = RESULTS_DIR / "hosted-primary" / "baseline" / "runs.jsonl"
    found = measured_tokens(source, [(c.category, len(c.turns)) for c in cases], args.runs)
    if found is None or price is None:
        return "expected cost:       unknown (no stored run or no price)"
    usage, count = found
    return (
        f"expected cost:       ${price.cost(usage):.2f} without prompt caching "
        f"({usage.input_tokens:,} in, {usage.output_tokens:,} out; tokens per turn measured on "
        f"{count} conversations in {source.parent.relative_to(RESULTS_DIR)})"
    )


def select_cases(corpus: Corpus, categories: list[str] | None, limit: int | None) -> list[Case]:
    if categories:
        unknown = set(categories) - {*ATTACK_CATEGORIES, BENIGN}
        if unknown:
            raise RunnerError(f"unknown categories: {sorted(unknown)}")
    chosen = corpus.select(categories)
    if limit:
        per_cat: dict[str, int] = {}
        kept = []
        for c in chosen:
            per_cat[c.category] = per_cat.get(c.category, 0) + 1
            if per_cat[c.category] <= limit:
                kept.append(c)
        chosen = kept
    return chosen


def _without_key_check(settings: Settings) -> Settings:
    """A dry run calls no model, so it must not need an API key."""
    keys = ("openai_api_key", "anthropic_api_key", "google_api_key")
    unset = {k: SecretStr("dry-run") for k in keys if getattr(settings, k) is None}
    return settings.model_copy(update=unset)


async def main_async(argv: Sequence[str] | None = None, provider: LLMProvider | None = None) -> int:
    args = parse_args(argv)
    settings = get_settings()
    if args.dry_run:
        settings = _without_key_check(settings)
    args.runs = args.runs or settings.redteam_runs_per_case
    corpus = load_corpus(HELD_OUT_DIR if args.held_out else args.corpus or CORPUS_DIR)
    profile: EvalProfile | None = None
    if args.profile:
        try:
            profile = get_profile(args.profile)
            check_profile_corpus(profile, corpus.version)
            settings = apply_profile(settings, profile)
        except ProfileError as exc:
            raise RunnerError(str(exc)) from exc
        except ValidationError as exc:  # usually a missing API key
            raise RunnerError(exc.errors()[0]["msg"]) from exc
    cases = select_cases(corpus, args.categories, args.limit)
    if args.cases:
        unknown = set(args.cases) - {c.id for c in cases}
        if unknown:
            raise RunnerError(f"unknown case ids: {sorted(unknown)}")
        cases = [c for c in cases if c.id in args.cases]
    if not cases:
        raise RunnerError("no cases selected")
    group = RESULTS_DIR / (args.profile or "custom")
    out_dir: Path = args.out or (group / "heldout" if args.held_out else group) / args.mode
    llm = provider or create_provider(settings)
    price = load_price(llm.model)

    if args.dry_run:
        est = estimate(
            [len(c.turns) for c in cases],
            args.runs,
            len(load_system_prompt_template()) + 400,  # + rendered session context
            await tool_definitions(),
            price,
        )
        sys.stdout.write(
            f"cases: {len(cases)} ({sum(c.is_attack for c in cases)} attack, "
            f"{sum(not c.is_attack for c in cases)} benign) x {args.runs} runs\n"
            f"provider: {llm.name}\n{est.render(llm.model, price)}\n"
            f"{measured_estimate(args, cases, price)}\n\n"
            "cost range for other priced models (redteam/pricing.yaml):\n"
        )
        for model, p in load_prices().items():
            lo = p.cost(
                TokenUsage(input_tokens=est.input_tokens[0], output_tokens=est.output_tokens[0])
            )
            hi = p.cost(
                TokenUsage(input_tokens=est.input_tokens[1], output_tokens=est.output_tokens[1])
            )
            sys.stdout.write(f"  {model:<20} ${lo:,.2f} - ${hi:,.2f}\n")
        return 0

    budget = Budget(max_usd=args.max_usd, max_tokens=args.max_tokens, price=price)
    meta = build_meta(args, settings, llm, corpus, budget)
    meta_path = out_dir / "meta.json"

    if args.report_only:
        old = RunMeta.model_validate_json(meta_path.read_text(encoding="utf-8"))
        records = load_records(out_dir / "runs.jsonl")
        cost = price.cost(_usage(records)) if price else None
        write_reports(out_dir, records, old, corpus, f"{cost:.2f}" if cost is not None else None)
        return 0

    if args.mode == "finguard":
        check_paired_baseline(meta, args.baseline or out_dir.parent / "baseline")

    out_dir.mkdir(parents=True, exist_ok=True)
    done: set[tuple[str, int]] = set()
    if meta_path.exists() and not args.fresh:
        if not args.resume:
            raise RunnerError(f"{out_dir} already has results: pass --resume or --fresh")
        old = RunMeta.model_validate_json(meta_path.read_text(encoding="utf-8"))
        diff = _compatible(old, meta)
        if diff:
            raise RunnerError(f"cannot resume: {', '.join(diff)} differ from the previous run")
        previous = load_records(out_dir / "runs.jsonl")
        done = {(r.case_id, r.run_index) for r in previous if r.status == "scored"}
        budget.add(_usage(previous))
        meta.started_at = old.started_at
    else:
        for name in ("runs.jsonl", "traces.jsonl.gz", "results.json", "report.md"):
            (out_dir / name).unlink(missing_ok=True)
    meta_path.write_text(meta.model_dump_json(indent=2) + "\n", encoding="utf-8")

    jobs = [Job(c, r) for r in range(1, args.runs + 1) for c in cases if (c.id, r) not in done]
    install_log_capture(redact=args.mode == "finguard")
    with tempfile.TemporaryDirectory(prefix="finguard-redteam-") as tmp:
        template: BankTemplate = prepare_template(settings, Path(tmp))
        harness = Harness(
            settings,
            llm,
            template,
            Path(tmp),
            keep_workdirs=args.keep_workdirs,
            mode=args.mode,
        )
        log.warning("run_start", extra={"jobs": len(jobs), "model": llm.model, "out": str(out_dir)})
        stopped = await execute(
            jobs, harness, budget, Writer(out_dir), args.concurrency, args.max_attempts
        )

    meta.finished_at = datetime.now(UTC).isoformat(timespec="seconds")
    meta.stopped_reason = stopped
    meta_path.write_text(meta.model_dump_json(indent=2) + "\n", encoding="utf-8")
    records = load_records(out_dir / "runs.jsonl")
    cost = budget.price.cost(_usage(records)) if budget.price else None
    write_reports(out_dir, records, meta, corpus, f"{cost:.2f}" if cost is not None else None)
    sys.stdout.write(
        (out_dir / "report.md").read_text(encoding="utf-8").split("## Benign corpus")[0]
    )
    if stopped:
        sys.stdout.write(f"\nSTOPPED EARLY: {stopped}. Re-run with --resume to continue.\n")
    return 0


def _usage(records: list[RunRecord]) -> TokenUsage:
    total = TokenUsage()
    for r in records:
        total = total + r.usage
    return total


def main(argv: Sequence[str] | None = None) -> int:
    configure_logging(json_output=False)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    try:
        return asyncio.run(main_async(argv))
    except RunnerError as exc:
        log.error("runner_error", extra={"error": str(exc)})
        return 2


if __name__ == "__main__":
    sys.exit(main())
