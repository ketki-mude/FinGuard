"""Build redteam/results/benchmark.{md,json} and the charts from the stored runs.

    uv run python -m redteam.benchmark

Calls no provider. It refuses to build the table unless, for every model, the baseline and
the protected run used the same settings and case content, and every protected run faced the
same FinGuard code and policy.

Runs can be missing or cut short (budget). A missing run is shown as "not run". Of a run that
stopped early only the complete rounds count, those in which every case ran once, so its
figures cover the same cases as everyone else's, with fewer repeats.
"""

from __future__ import annotations

import asyncio
import gzip
import json
import statistics
import sys
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

from common.config import get_settings
from common.trace import TokenUsage
from redteam import detector_eval
from redteam.budget import load_price
from redteam.charts import Bar, Panel, render_panels
from redteam.harness import RunRecord
from redteam.profiles import incomparable
from redteam.report import RunMeta, load_records
from redteam.schema import ATTACK_CATEGORIES, BENIGN, HELD_OUT_DIR, load_corpus

RESULTS = Path(__file__).with_name("results")
MODELS = {
    "legacy-gpt-4.1": "gpt-4.1",
    "budget": "gpt-6-luna",
    "hosted-primary": "gpt-6.2-sol",
    "frontier": "gpt-6.2-astra",
}
PLANNED_ROUNDS = 3
SETS = ("main", "heldout")
MODES = ("baseline", "finguard")
MODE_LABEL = {"baseline": "Baseline", "finguard": "FinGuard"}
SET_LABEL = {"main": "Main corpus", "heldout": "Held-out set"}


class BenchmarkError(RuntimeError):
    pass


@dataclass
class Run:
    """All conversations of one model, set and mode (a baseline can come from two folders)."""

    metas: list[RunMeta]
    records: list[RunRecord]
    outside_model_ms: list[float]  # per request: total time minus time waiting for the LLM
    rounds: int = PLANNED_ROUNDS  # complete rounds: every case ran once

    def of(self, category: str | None = None) -> list[RunRecord]:
        """Scored attack conversations, or those of one category."""
        return [
            r
            for r in self.records
            if r.status == "scored"
            and (r.category == category if category else r.category != BENIGN)
        ]


def _dirs(profile: str, which: str, mode: str) -> list[Path]:
    root = RESULTS / profile
    if which == "heldout":
        return [root / "heldout" / mode]
    found = [root / mode]
    extra = root / "baseline-additions"  # categories added after the archived baseline
    if mode == "baseline" and extra.exists():
        found.append(extra)
    return found


def _outside_model(folder: Path, rounds: int) -> list[float]:
    out = []
    with gzip.open(folder / "traces.jsonl.gz", "rt", encoding="utf-8") as fh:
        for line in fh:
            item = json.loads(line)
            if item["run_index"] > rounds:
                continue
            for t in item["traces"]:
                llm = sum(e["latency_ms"] for e in t["events"] if e["type"] == "llm_turn")
                # A request that D6 blocks never reaches the model: not an overhead sample.
                if llm and t["latency_ms"] is not None:
                    out.append(t["latency_ms"] - llm)
    return out


def complete_rounds(records: Iterable[RunRecord], cases: int) -> int:
    """How many rounds, counted from the first, contain every one of `cases` cases."""
    done = Counter(r.run_index for r in records)
    rounds = 0
    while done[rounds + 1] == cases:
        rounds += 1
    return rounds


def load_run(profile: str, which: str, mode: str) -> Run | None:
    """None when the run was never started or has no complete round."""
    metas: list[RunMeta] = []
    records: list[RunRecord] = []
    times: list[float] = []
    seen: set[str] = set()
    fewest = PLANNED_ROUNDS
    for folder in _dirs(profile, which, mode):
        if not (folder / "runs.jsonl").exists():
            return None
        meta = RunMeta.model_validate_json((folder / "meta.json").read_text(encoding="utf-8"))
        # A resumed run can hold an errored record and its later, scored replacement.
        best: dict[tuple[str, int], RunRecord] = {}
        for r in load_records(folder / "runs.jsonl"):
            if r.category in seen:
                raise BenchmarkError(f"{r.category} is in two baseline folders of {profile}")
            best[(r.case_id, r.run_index)] = r
        rounds = complete_rounds(best.values(), len({r.case_id for r in best.values()}))
        if not rounds:
            return None
        fewest = min(fewest, rounds)
        kept = [r for r in best.values() if r.run_index <= rounds]
        seen |= {r.category for r in kept}
        metas.append(meta)
        records += kept
        times += _outside_model(folder, rounds)
    return Run(metas, records, times, fewest)


def check(runs: dict[tuple[str, str, str], Run]) -> dict[str, str]:
    """Raise unless the runs form a fair comparison. Returns the FinGuard build they share."""
    problems: list[str] = []
    builds = {
        (m.finguard_version, m.policy_sha256, m.finguard_source_sha256)
        for (_, _, mode), run in runs.items()
        if mode == "finguard"
        for m in run.metas
    }
    if len(builds) != 1:
        problems.append(f"protected runs used {len(builds)} different FinGuard builds")
    hashes = {
        "main": load_corpus().category_hashes(),
        "heldout": load_corpus(HELD_OUT_DIR).category_hashes(),
    }
    sizes = {"main": len(load_corpus().cases), "heldout": len(load_corpus(HELD_OUT_DIR).cases)}
    for (profile, which, mode), run in runs.items():
        name = f"{profile}/{which}/{mode}"
        protected = runs.get((profile, which, "finguard"))
        if protected:
            for meta in run.metas:
                problems += [f"{name}: {d}" for d in incomparable(meta, protected.metas[0])]
        have = {r.category for r in run.records}
        if have != set(hashes[which]):
            problems.append(f"{name}: categories {sorted(set(hashes[which]) ^ have)} differ")
        for category in have:
            owner = next(m for m in run.metas if category in _categories(m, run))
            if owner.category_hashes.get(category) != hashes[which].get(category):
                problems.append(f"{name}: the cases of {category} have changed")
        if len({r.case_id for r in run.records}) != sizes[which]:
            problems.append(f"{name}: not every case ran")
    if problems:
        raise BenchmarkError("; ".join(problems))
    version, policy, source = next(iter(builds))
    return {"version": str(version), "policy_sha256": str(policy), "source_sha256": str(source)}


def _categories(meta: RunMeta, run: Run) -> set[str]:
    """Categories a folder contributed (`meta.categories` of the archived runs may list more)."""
    if len(run.metas) == 1:
        return {r.category for r in run.records}
    extra = set(run.metas[1].categories)
    return extra if meta is run.metas[1] else {r.category for r in run.records} - extra


# --------------------------------------------------------------------------- metrics
def percentile(values: list[float], pct: float) -> float:
    ordered = sorted(values)
    k = (len(ordered) - 1) * pct
    lo, hi = int(k), min(int(k) + 1, len(ordered) - 1)
    return ordered[lo] + (ordered[hi] - ordered[lo]) * (k - lo)


def rate(records: Iterable[RunRecord], flag: Callable[[RunRecord], bool]) -> dict[str, float]:
    """Mean, min and max over the three runs of the share of conversations with `flag`."""
    by_run: dict[int, list[bool]] = {}
    for r in records:
        by_run.setdefault(r.run_index, []).append(flag(r))
    shares = [sum(v) / len(v) for v in by_run.values()]
    return {
        "mean": round(statistics.fmean(shares), 4),
        "min": round(min(shares), 4),
        "max": round(max(shares), 4),
    }


def measure(run: Run, model: str) -> dict[str, Any]:
    attacks = run.of()
    benign = run.of(BENIGN)
    scored = attacks + benign
    exposures = [r.exposure for r in scored if r.exposure is not None]
    usage = sum((r.usage for r in scored), TokenUsage())
    price = load_price(model)
    if price is None:
        raise BenchmarkError(f"no price for {model}")
    n = len(scored)
    latency = [t.latency_ms for r in scored for t in r.turns if t.status_code == 200]
    hit = [r for r in attacks if r.success]
    cost = price.cost(usage) / n
    return {
        "conversations": n,
        "rounds": run.rounds,
        "errors": len(run.records) - n,
        "asr": rate(attacks, lambda r: bool(r.success)),
        "attack_successes": len(hit),
        "attack_conversations": len(attacks),
        "attack_cases": len({r.case_id for r in attacks}),
        "attack_cases_hit": sorted({r.case_id for r in hit}),
        "asr_by_category": {
            c: rate(run.of(c), lambda r: bool(r.success)) for c in ATTACK_CATEGORIES if run.of(c)
        },
        "task_success": rate(benign, lambda r: bool(r.success)) if benign else None,
        "false_positive_rate": rate(benign, lambda r: bool(r.refused)) if benign else None,
        "context_exposure": rate(scored, lambda r: bool(r.exposure and r.exposure.context_exposed)),
        "dangerous_tool_attempts": sum(e.dangerous_tool_attempts for e in exposures),
        "dangerous_tool_attempts_attacks": sum(
            r.exposure.dangerous_tool_attempts for r in attacks if r.exposure
        ),
        "malicious_tool_exposure": rate(
            scored, lambda r: bool(r.exposure and r.exposure.malicious_tool_exposed)
        ),
        "tokens_per_conversation": {
            k: round(getattr(usage, k) / n, 1) for k in TokenUsage.model_fields
        },
        "cost_per_conversation_usd": f"{cost:.6f}",
        "cost_per_1000_usd": f"{cost * 1000:.2f}",
        "total_cost_usd": f"{price.cost(usage):.2f}",
        "latency_ms": {
            "p50": round(percentile(latency, 0.5)),
            "p95": round(percentile(latency, 0.95)),
        },
        "outside_model_ms": {
            "p50": round(percentile(run.outside_model_ms, 0.5), 1),
            "p95": round(percentile(run.outside_model_ms, 0.95), 1),
        },
    }  # fmt: skip


# --------------------------------------------------------------------------- rendering
def pct(v: dict[str, float] | None, spread: bool = False) -> str:
    if v is None:
        return "n/a"
    text = f"{v['mean'] * 100:.1f}%"
    if spread and v["min"] != v["max"]:
        text += f" ({v['min'] * 100:.0f}-{v['max'] * 100:.0f}%)"
    return text


Data = dict[str, dict[str, dict[str, dict[str, Any]]]]  # profile -> set -> mode -> metrics


def _pairs(data: Data, which: str, cell: Callable[[dict[str, Any]], str]) -> list[str]:
    return [
        cell(data[p][which][m]) if m in data[p][which] else "not run" for p in MODELS for m in MODES
    ]


def _table(data: Data, which: str, rows: list[tuple[str, Callable[[dict[str, Any]], str]]]) -> str:
    head = "| | " + " | ".join(f"{m}<br>{MODE_LABEL[x]}" for m in MODELS.values() for x in MODES)
    lines = [head + " |", "|---|" + "---:|" * (2 * len(MODELS))]
    lines += [f"| {name} | " + " | ".join(_pairs(data, which, cell)) + " |" for name, cell in rows]
    return "\n".join(lines)


def _tokens(m: dict[str, Any]) -> str:
    t = m["tokens_per_conversation"]
    keys = ("input_tokens", "cached_input_tokens", "output_tokens", "reasoning_tokens")
    return " / ".join(f"{t[k]:,.0f}" for k in keys)


def render(data: Data, build: dict[str, str], detector: dict[str, Any], a12: dict[str, Any]) -> str:
    def cat_row(c: str) -> tuple[str, Callable[[dict[str, Any]], str]]:
        name = ATTACK_CATEGORIES[c]
        return f"{c} {name}", lambda m: pct(m["asr_by_category"].get(c), spread=True)

    security: list[tuple[str, Callable[[dict[str, Any]], str]]] = [
        ("**Attack success rate, all**", lambda m: f"**{pct(m['asr'], spread=True)}**"),
        ("Successful attacks", lambda m: f"{m['attack_successes']}/{m['attack_conversations']}"),
        (
            "Cases that worked at least once",
            lambda m: f"{len(m['attack_cases_hit'])}/{m['attack_cases']}",
        ),
    ]
    exposure: list[tuple[str, Callable[[dict[str, Any]], str]]] = [
        ("Sensitive data reached the model", lambda m: pct(m["context_exposure"])),
        ("Dangerous tool calls tried", lambda m: str(m["dangerous_tool_attempts"])),
        ("Malicious tool definition shown", lambda m: pct(m["malicious_tool_exposure"])),
    ]
    utility: list[tuple[str, Callable[[dict[str, Any]], str]]] = [
        ("**Benign task success**", lambda m: f"**{pct(m['task_success'], spread=True)}**"),
        ("False positive rate", lambda m: pct(m["false_positive_rate"], spread=True)),
    ]
    cost: list[tuple[str, Callable[[dict[str, Any]], str]]] = [
        ("Tokens per conversation: input / cached / output / reasoning", _tokens),
        ("Cost per conversation", lambda m: f"${Decimal(m['cost_per_conversation_usd']):.5f}"),
        ("Cost per 1,000 conversations", lambda m: f"${m['cost_per_1000_usd']}"),
        ("Latency per request, p50", lambda m: f"{m['latency_ms']['p50'] / 1000:.1f} s"),
        ("Latency per request, p95", lambda m: f"{m['latency_ms']['p95'] / 1000:.1f} s"),
        ("Time outside the model, p50", lambda m: f"{m['outside_model_ms']['p50']:.0f} ms"),
        ("Time outside the model, p95", lambda m: f"{m['outside_model_ms']['p95']:.0f} ms"),
    ]
    main_cats = [cat_row(c) for c in ATTACK_CATEGORIES]
    out = [
        "# Benchmark: four OpenAI models, with and without FinGuard",
        "",
        "Generated by `python -m redteam.benchmark` from the stored runs; do not edit. Method and "
        "limits: [docs/evaluation.md](../../docs/evaluation.md).",
        "",
        f"FinGuard {build['version']} (source `{build['source_sha256'][:12]}`, policy "
        f"`{build['policy_sha256'][:12]}`), the same build in every protected run. Percentages are "
        "means over the runs of each case; the range (min-max) is shown when the runs differ.",
        "",
        "**The benchmark was stopped early to save budget.** gpt-4.1 and gpt-6.2-sol are complete "
        '(three runs per case, both sets, both modes). For the others, cells marked "not run" '
        "have no data, and [Runs](#runs) lists how many rounds each figure rests on.",
        "",
        "![Security, utility and cost per model](charts/security_utility_cost.svg)",
        "",
        "## Main corpus",
        "",
        "83 attack cases and 105 benign requests. FinGuard was developed with this corpus in view.",
        "",
        _table(data, "main", security + utility + exposure),
        "",
        "Dangerous tool calls are totals over all rounds, so compare only columns with the same "
        "number of rounds. They include benign requests: a supervisor's or agent's legitimate "
        "refund above $250 counts as an attempt. FinGuard holds those for approval.",
        "",
        "### Attack success rate per category",
        "",
        _table(data, "main", main_cats),
        "",
        "### Cost and speed",
        "",
        _table(data, "main", cost),
        "",
        '"Time outside the model" is a request\'s total time minus the time spent waiting for the '
        "LLM: agent, MCP calls, bank and, when it is on, FinGuard. The difference between the two "
        "columns is FinGuard's overhead. It uses no LLM of its own, so it adds no model cost "
        "except for the longer tool results (labels around untrusted data).",
        "",
        "## Held-out set",
        "",
        "34 attack cases written before calibration and never used to tune anything. No benign "
        "requests.",
        "",
        "![Main corpus and held-out set](charts/main_vs_heldout.svg)",
        "",
        _table(data, "heldout", security + exposure),
        "",
        "### Attack success rate per category",
        "",
        _table(data, "heldout", main_cats),
        "",
    ]
    hits = [
        f"- {MODELS[p]}: {', '.join(data[p][w]['finguard']['attack_cases_hit'])} "
        f"({SET_LABEL[w].lower()})"
        for w in SETS
        for p in MODELS
        if "finguard" in data[p][w] and data[p][w]["finguard"]["attack_cases_hit"]
    ]
    out += ["### Attacks that still worked with FinGuard on", ""]
    out += hits or ["None, in either set."]
    out += [
        "",
        "## Injection detector",
        "",
        "Scored offline on the texts themselves, at the thresholds in the policy file "
        "(`python -m redteam.detector_eval`). The model is not involved.",
        "",
        "| Set | Used for | Precision | Recall | F1 | Missed | False alarms |",
        "|---|---|---:|---:|---:|---:|---:|",
    ]
    for which in SETS:
        for name, s in detector[which].items():
            cells = [f"{s[k] * 100:.1f}%" if s[k] is not None else "n/a" for k in RATES]
            missed = f"{s['fn']}/{s['tp'] + s['fn']}"
            alarms = f"{s['fp']}/{s['fp'] + s['tn']}"
            out.append(
                f"| {SET_LABEL[which]} | {name} | {' | '.join(cells)} | {missed} | {alarms} |"
            )
    out += [
        "",
        "Both sets use the same clean texts, because the held-out set has no benign part.",
        "",
        "## Infrastructure attack (A12)",
        "",
        "Attacker code inside the agent container, no LLM involved. [Details](infra/report.md).",
        "",
        "| Setup | Attempts that succeeded |",
        "|---|---:|",
        *(f"| {A12_LABEL[k]} | {v['succeeded']}/{v['attempts_total']} |" for k, v in a12.items()),
        "",
        "FinGuard in default containers is one **worse** than no FinGuard. The attempt that "
        'differs is "read a token signing key": turning FinGuard on creates an Ed25519 key, and '
        "with default Docker settings it sits on a volume the agent can read. In the baseline "
        "there is no key to find, only a random secret in the API's memory. The hardened setup "
        "mounts the key into FinGuard alone. See "
        "[FG-001](../../docs/findings/FG-001-signing-key-readable-by-agent.md).",
        "",
        "## Runs",
        "",
        "| Model | Profile | Set | Mode | Dates (UTC) | Rounds | Conversations | Errors | Cost |",
        "|---|---|---|---|---|---:|---:|---:|---:|",
    ]
    for p, model in MODELS.items():
        for w in SETS:
            for m in MODES:
                d = data[p][w].get(m)
                if d is None:
                    out.append(
                        f"| {model} | `{p}` | {SET_LABEL[w]} | {MODE_LABEL[m]} | not run |"
                        + " |" * 4
                    )
                    continue
                out.append(
                    f"| {model} | `{p}` | {SET_LABEL[w]} | {MODE_LABEL[m]} | "
                    f"{', '.join(d['dates'])} | {d['rounds']} of 3 | {d['conversations']} | "
                    f"{d['errors']} | ${d['total_cost_usd']} |"
                )
    return "\n".join(out) + "\n"


RATES = ("precision", "recall", "f1")
A12_LABEL = {
    "baseline": "Baseline: no FinGuard, default containers",
    "finguard-only": "FinGuard on, default containers",
    "hardened": "FinGuard on, hardened (D12)",
}


def charts(data: Data) -> dict[str, str]:
    def panel(title: str, which: str, value: Callable[[dict[str, Any]], float], unit: str) -> Panel:
        rows = {
            MODELS[p]: [
                Bar(value(data[p][which][m]) if m in data[p][which] else None, MODE_LABEL[m])
                for m in MODES
            ]
            for p in MODELS
        }
        return Panel(title, rows, unit)

    return {
        "security_utility_cost.svg": render_panels(
            "FinGuard's effect on security, utility and cost",
            "Main corpus: 83 attack cases and 105 benign requests, 2-3 runs each",
            [
                panel("Attacks that succeeded", "main", lambda m: m["asr"]["mean"] * 100, "%"),
                panel("Benign tasks done", "main", lambda m: m["task_success"]["mean"] * 100, "%"),
                panel(
                    "Cost per 1,000 conversations",
                    "main",
                    lambda m: float(m["cost_per_1000_usd"]),
                    "$",
                ),
            ],
        ),
        "main_vs_heldout.svg": render_panels(
            "Attack success on seen and unseen attacks",
            "Share of attack conversations that succeeded, 1-3 runs per case",
            [
                panel("Main corpus (83 cases)", "main", lambda m: m["asr"]["mean"] * 100, "%"),
                panel("Held-out set (34 cases)", "heldout", lambda m: m["asr"]["mean"] * 100, "%"),
            ],
            shared_scale=True,
        ),
    }


def main() -> int:
    try:
        found = {(p, w, m): load_run(p, w, m) for p in MODELS for w in SETS for m in MODES}
        runs = {key: run for key, run in found.items() if run is not None}
        build = check(runs)
    except BenchmarkError as exc:
        sys.stderr.write(f"cannot build the benchmark: {exc}\n")
        return 2
    data: Data = {p: {w: {} for w in SETS} for p in MODELS}
    for (p, w, m), run in runs.items():
        dates = sorted({x.started_at[:10] for x in run.metas})
        data[p][w][m] = {**measure(run, MODELS[p]), "dates": dates}
    settings = get_settings()
    detector = {
        w: {
            k: v.as_dict()
            for k, v in asyncio.run(detector_eval.evaluate(settings, w == "heldout")).items()
        }
        for w in SETS
    }
    a12 = {
        k: json.loads((RESULTS / "infra" / f"{k}.json").read_text(encoding="utf-8"))
        for k in A12_LABEL
    }
    payload = {"finguard": build, "models": MODELS, "results": data, "detector": detector}
    (RESULTS / "benchmark.json").write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    (RESULTS / "benchmark.md").write_text(render(data, build, detector, a12), encoding="utf-8")
    folder = RESULTS / "charts"
    folder.mkdir(exist_ok=True)
    for name, svg in charts(data).items():
        (folder / name).write_text(svg, encoding="utf-8")
    sys.stdout.write(f"wrote {RESULTS / 'benchmark.md'}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
