"""(Re)create and seed the synthetic bank database, and write the fixture manifest.

    uv run python -m bank_data.seed --reset
    uv run python -m bank_data.seed --reset --seed 42 --customers 30

Without --reset the command refuses to touch a database that already has customers.
"""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Sequence
from pathlib import Path

from bank_data.db import (
    create_schema,
    customer_count,
    make_engine,
    make_session_factory,
    reset_schema,
    restrict_to_owner,
)
from bank_data.generator import generate_bank
from bank_data.manifest import FixtureManifest, save_manifest
from bank_data.users import StaffUser, build_users, load_staff, write_credentials
from common.config import get_settings
from common.logging import configure_logging, get_logger
from common.passwords import DEFAULT_COST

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
    staff: list[StaffUser] | None = None,
    demo_password: str | None = None,
    credentials_path: Path | None = None,
    password_cost: int = DEFAULT_COST,
) -> FixtureManifest:
    """Create the schema, insert the synthetic bank and demo users, write the manifest.

    Customers always get a login (username = lower-case customer id); staff come from
    `staff`. Without `demo_password`, each user gets a random password, written to
    `credentials_path`.
    """
    engine = make_engine(database_url)
    try:
        if reset:
            reset_schema(engine)
        else:
            create_schema(engine)
        restrict_to_owner(database_url)
        session_factory = make_session_factory(engine)
        if customer_count(session_factory) > 0:
            raise AlreadySeededError(
                "database already contains customers; re-run with --reset to recreate it"
            )
        bank = generate_bank(seed, num_customers)
        if bank.manifest is None:  # pragma: no cover - generate_bank always sets it
            raise RuntimeError("generator produced no manifest")
        users = build_users(bank.customers, staff or [], demo_password, cost=password_cost)
        with session_factory.begin() as session:
            session.add_all(bank.all_rows())
            session.flush()
            session.add_all(users.users)
        save_manifest(bank.manifest, manifest_path)
        if credentials_path is not None:
            write_credentials(credentials_path, users, shared_password=demo_password is not None)
        log.info(
            "bank_seeded",
            extra={
                "customers": len(bank.customers),
                "accounts": len(bank.accounts),
                "cards": len(bank.cards),
                "transactions": len(bank.transactions),
                "poisoned_memos": len(bank.manifest.poisoned_memos),
                "users": len(users.users),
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
    parser.add_argument("--demo-users", type=Path, default=settings.demo_users_path)
    parser.add_argument("--credentials", type=Path, default=settings.demo_credentials_path)
    args = parser.parse_args(argv)

    configure_logging()
    os.umask(0o077)  # the database, manifest and credentials are for their owner only
    password = settings.demo_user_password
    try:
        manifest = seed_database(
            args.database_url,
            args.manifest,
            seed=args.seed,
            num_customers=args.customers,
            reset=args.reset,
            staff=load_staff(args.demo_users),
            demo_password=password.get_secret_value() if password else None,
            credentials_path=args.credentials,
        )
    except (AlreadySeededError, ValueError, FileNotFoundError) as exc:
        log.error("seed_failed", extra={"error": str(exc)})
        return 2
    sys.stdout.write(
        f"Seeded {manifest.num_customers} customers (seed={manifest.seed}) into "
        f"{args.database_url}\nFixture manifest: {args.manifest}\n"
        f"Demo users: {args.credentials}\n"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
