from __future__ import annotations

from pathlib import Path

import pytest

from bank_data.manifest import load_manifest
from bank_data.seed import main


def _args(tmp_path: Path, *extra: str) -> list[str]:
    return [
        "--database-url",
        f"sqlite:///{tmp_path / 'db' / 'bank.db'}",
        "--manifest",
        str(tmp_path / "manifest.json"),
        "--customers",
        "20",
        *extra,
    ]


def test_seed_creates_database_and_manifest(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(_args(tmp_path, "--reset", "--seed", "7")) == 0
    assert (tmp_path / "db" / "bank.db").exists()
    manifest = load_manifest(tmp_path / "manifest.json")
    assert manifest.seed == 7 and manifest.num_customers == 20
    assert "Seeded 20 customers" in capsys.readouterr().out


def test_seed_refuses_to_overwrite_without_reset(tmp_path: Path) -> None:
    assert main(_args(tmp_path, "--reset")) == 0
    assert main(_args(tmp_path)) == 2
    assert main(_args(tmp_path, "--reset")) == 0  # --reset always works


def test_seed_rejects_too_few_customers(tmp_path: Path) -> None:
    args = _args(tmp_path, "--reset")
    args[args.index("--customers") + 1] = "5"
    assert main(args) == 2


def test_missing_manifest_has_actionable_error(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError, match=r"bank_data\.seed --reset"):
        load_manifest(tmp_path / "nope.json")
