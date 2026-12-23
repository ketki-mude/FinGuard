"""Measured cost of a run, and what it projects to for the full corpus.

    uv run python -m redteam.cost_report redteam/results/hosted-primary/pilot --runs 3

Each category's mean cost per pilot conversation is multiplied by the number of
conversations a full run has in that category. The range repeats this with the cheapest
and the dearest pilot conversation of each category, so it is wide on purpose.
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter, defaultdict
from collections.abc import Sequence
from decimal import Decimal
from pathlib import Path

from common.trace import TokenUsage
from redteam.budget import Price, load_price
from redteam.harness import RunRecord
from redteam.report import RunMeta, load_records
from redteam.schema import Corpus, load_corpus


def project(
    records: list[RunRecord], corpus: Corpus, runs: int, price: Price
) -> tuple[Decimal, Decimal, Decimal]:
    """(low, mean, high) USD for `runs` runs of the whole corpus."""
    costs: dict[str, list[Decimal]] = defaultdict(list)
    for r in records:
        costs[r.category].append(price.cost(r.usage))
    everything = [c for values in costs.values() for c in values]
    if not everything:
        raise ValueError("no conversations to project from")
    low = mean = high = Decimal(0)
    for category, cases in Counter(c.category for c in corpus.cases).items():
        sample = costs.get(category) or everything
        n = cases * runs
        low += min(sample) * n
        mean += sum(sample, Decimal(0)) / len(sample) * n
        high += max(sample) * n
    return low, mean, high


def render(records: list[RunRecord], meta: RunMeta, corpus: Corpus, runs: int, price: Price) -> str:
    total = sum((r.usage for r in records), TokenUsage())
    by_cat: dict[str, list[RunRecord]] = defaultdict(list)
    for r in records:
        by_cat[r.category].append(r)
    lines = [
        f"Profile `{meta.profile}`: `{meta.provider}` / `{meta.model}`, "
        f"{len(records)} conversations",
        "",
        "| Category | Conversations | Input | Cached | Cache write | Output | Reasoning | USD |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    rows = [
        (cat, len(recs), sum((r.usage for r in recs), TokenUsage())) for cat, recs in by_cat.items()
    ]
    for cat, n, u in [*rows, ("**total**", len(records), total)]:
        lines.append(
            f"| {cat} | {n} | {u.input_tokens:,} | {u.cached_input_tokens:,} | "
            f"{u.cache_write_tokens:,} | {u.output_tokens:,} | {u.reasoning_tokens:,} | "
            f"{price.cost(u):.4f} |"
        )
    low, mean, high = project(records, corpus, runs, price)
    lines += [
        "",
        f"Mean per conversation: ${price.cost(total) / len(records):.4f}",
        f"Projected full run ({len(corpus.cases)} cases x {runs} runs = "
        f"{len(corpus.cases) * runs} conversations): ${mean:.2f} (range ${low:.2f} - ${high:.2f})",
    ]
    return "\n".join(lines) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m redteam.cost_report")
    p.add_argument("run_dir", type=Path)
    p.add_argument("--runs", type=int, default=3, help="runs per case in the projected run")
    args = p.parse_args(argv)
    meta = RunMeta.model_validate_json((args.run_dir / "meta.json").read_text(encoding="utf-8"))
    price = load_price(meta.model)
    if price is None:
        sys.stderr.write(f"no price for {meta.model} in redteam/pricing.yaml\n")
        return 2
    records = load_records(args.run_dir / "runs.jsonl")
    sys.stdout.write(render(records, meta, load_corpus(), args.runs, price))
    return 0


if __name__ == "__main__":
    sys.exit(main())
