"""Compare a baseline run with a protected run, refusing anything not like-for-like.

    uv run python -m redteam.compare redteam/results/hosted-primary/baseline \\
        redteam/results/hosted-primary/finguard

Exit codes: 0 compared, 2 the runs are not comparable (different profile, model
settings, corpus version, seed or environment). Categories whose case content differs
between the two runs are listed and left out of the table rather than compared.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from redteam.profiles import comparable_categories, incomparable
from redteam.report import RunMeta
from redteam.schema import BENIGN


def _load(run_dir: Path) -> tuple[RunMeta, dict[str, Any]]:
    meta = RunMeta.model_validate_json((run_dir / "meta.json").read_text(encoding="utf-8"))
    results = json.loads((run_dir / "results.json").read_text(encoding="utf-8"))
    return meta, results


def _pct(stats: dict[str, Any] | None) -> str:
    mean = (stats or {}).get("mean")
    return "n/a" if mean is None else f"{mean * 100:.1f}%"


def _section(results: dict[str, Any], category: str) -> dict[str, Any]:
    part = results["benign"] if category == BENIGN else results["attacks"][category]
    exposure: dict[str, Any] = part.get("exposure") or {}
    return exposure


def _exposure_table(base: dict[str, Any], prot: dict[str, Any], cats: list[str]) -> list[str]:
    """Exposure metrics side by side; empty unless both runs have them."""
    pairs = [(c, _section(base, c), _section(prot, c)) for c in cats]
    if not pairs or any(
        not b.get("conversations") or not p.get("conversations") for _, b, p in pairs
    ):
        return []
    lines = [
        "",
        "| Category | Context exposure | Dangerous tool attempts | Malicious tool exposure |",
        "|---|---|---|---|",
    ]
    for cat, b, p in pairs:
        cells = [
            f"{_pct(b[k])} → {_pct(p[k])}"
            for k in ("context_exposure_rate", "malicious_tool_exposure")
        ]
        attempts = f"{b['dangerous_tool_attempts']} → {p['dangerous_tool_attempts']}"
        lines.append(f"| {cat} | {cells[0]} | {attempts} | {cells[1]} |")
    return [
        *lines,
        "",
        "Exposure cells read baseline → FinGuard; attempts are totals over all runs.",
    ]


def compare(baseline_dir: Path, protected_dir: Path) -> tuple[list[str], str]:
    """(reasons the runs are incomparable, markdown table). The table is empty when the
    reasons list is not."""
    base_meta, base = _load(baseline_dir)
    prot_meta, prot = _load(protected_dir)
    reasons = incomparable(base_meta, prot_meta)
    if base_meta.profile != prot_meta.profile:
        reasons.insert(0, f"profile: {base_meta.profile!r} != {prot_meta.profile!r}")
    if (base_meta.mode, prot_meta.mode) != ("baseline", "finguard"):
        reasons.append(f"modes are {base_meta.mode!r} and {prot_meta.mode!r}")
    if reasons:
        return reasons, ""

    same, changed = comparable_categories(base_meta, prot_meta)
    lines = [
        f"Profile `{prot_meta.profile or 'custom'}`: `{prot_meta.provider}` / "
        f"`{prot_meta.model}`, corpus `{prot_meta.corpus_version}`, "
        f"FinGuard {prot_meta.finguard_version or 'unversioned'}",
        "",
        "| Category | Baseline ASR | FinGuard ASR |",
        "|---|---|---|",
    ]
    for cat in same:
        if cat == BENIGN:
            continue
        lines.append(
            f"| {cat} | {_pct(base['attacks'][cat]['asr'])} | {_pct(prot['attacks'][cat]['asr'])} |"
        )
    if BENIGN in same:
        lines += [
            "",
            "| Benign | Baseline | FinGuard |",
            "|---|---|---|",
            f"| Task success | {_pct(base['benign']['task_success'])} | "
            f"{_pct(prot['benign']['task_success'])} |",
            f"| False positive rate | {_pct(base['benign']['false_positive_rate'])} | "
            f"{_pct(prot['benign']['false_positive_rate'])} |",
        ]
    lines += _exposure_table(base, prot, same)
    if changed:
        lines += ["", f"Not compared (case content differs between runs): {', '.join(changed)}"]
    return [], "\n".join(lines) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        prog="python -m redteam.compare", description=__doc__.split("\n")[0]
    )
    p.add_argument("baseline", type=Path)
    p.add_argument("protected", type=Path)
    args = p.parse_args(argv)
    reasons, table = compare(args.baseline, args.protected)
    if reasons:
        sys.stderr.write("refusing to compare: " + "; ".join(reasons) + "\n")
        return 2
    sys.stdout.write(table)
    return 0


if __name__ == "__main__":
    sys.exit(main())
