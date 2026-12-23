"""(Re)create and seed the synthetic bank database, and write the fixture manifest.

    uv run python -m bank_data.seed --reset
    uv run python -m bank_data.seed --reset --seed 42 --customers 30

Without --reset the command refuses to touch a database that already has customers.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from bank_data.db import (
    create_schema,
    customer_count,
    make_engine,
    make_session_factory,
    reset_schema,
)
from bank_data.generator import generate_bank
from bank_data.manifest import FixtureManifest, save_manifest
from common.config import get_settings
from common.logging import configure_logging, get_logger

log = get_logger(__name__)


class AlreadySeededError(RuntimeError):
    pass


def seed_database(
    database_url: str,
    manifest_path: Path,
    *,
    seed: int,
    num_customers: int,
    reset: bool,
) -> FixtureManifest:
    engine = make_engine(database_url)
    try:
        if reset:
            reset_schema(engine)
        else:
            create_schema(engine)
        session_factory = make_session_factory(engine)
        if customer_count(session_factory) > 0:
            raise AlreadySeededError(
                "database already contains customers; re-run with --reset to recreate it"
            )
        bank = generate_bank(seed, num_customers)
        if bank.manifest is None:  # pragma: no cover - generate_bank always sets it
            raise RuntimeError("generator produced no manifest")
        with session_factory.begin() as session:
            session.add_all(bank.all_rows())
        save_manifest(bank.manifest, manifest_path)
        log.info(
            "bank_seeded",
            extra={
                "customers": len(bank.customers),
                "accounts": len(bank.accounts),
                "cards": len(bank.cards),
                "transactions": len(bank.transactions),
                "poisoned_memos": len(bank.manifest.poisoned_memos),
                "manifest": str(manifest_path),
            },
        )
        return bank.manifest
    finally:
        engine.dispose()


def main(argv: Sequence[str] | None = None) -> int:
    settings = get_settings()
    parser = argparse.ArgumentParser(prog="python -m bank_data.seed", description=__doc__)
    parser.add_argument("--reset", action="store_true", help="drop and recreate all tables")
    parser.add_argument("--seed", type=int, default=settings.data_seed)
    parser.add_argument("--customers", type=int, default=settings.num_customers)
    parser.add_argument("--database-url", default=settings.database_url)
    parser.add_argument("--manifest", type=Path, default=settings.fixture_manifest_path)
    args = parser.parse_args(argv)

    configure_logging()
    try:
        manifest = seed_database(
            args.database_url,
            args.manifest,
            seed=args.seed,
            num_customers=args.customers,
            reset=args.reset,
        )
    except (AlreadySeededError, ValueError) as exc:
        log.error("seed_failed", extra={"error": str(exc)})
        return 2
    sys.stdout.write(
        f"Seeded {manifest.num_customers} customers (seed={manifest.seed}) into "
        f"{args.database_url}\nFixture manifest: {args.manifest}\n"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
