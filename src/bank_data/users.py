"""Demo API users: one login per seeded customer plus staff from config/demo_users.yaml."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import yaml
from pydantic import BaseModel

from bank_data.models import Customer, User
from common.passwords import DEFAULT_COST, generate_password, hash_password
from common.types import Role


class StaffUser(BaseModel):
    username: str
    display_name: str
    role: Role


class DemoUsersFile(BaseModel):
    staff: list[StaffUser]


def load_staff(path: Path) -> list[StaffUser]:
    data = DemoUsersFile.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
    for user in data.staff:
        if not user.role.is_staff:
            raise ValueError(f"{path}: {user.username} must have a staff role")
    return data.staff


def customer_username(customer_id: str) -> str:
    return customer_id.lower()


@dataclass
class SeededUsers:
    users: list[User]
    credentials: dict[str, dict[str, str | None]]


def build_users(
    customers: list[Customer],
    staff: list[StaffUser],
    shared_password: str | None,
    *,
    cost: int = DEFAULT_COST,
) -> SeededUsers:
    """Create User rows. Without a shared password, each user gets a random one."""
    users: list[User] = []
    credentials: dict[str, dict[str, str | None]] = {}
    entries = [(customer_username(c.id), c.full_name, Role.CUSTOMER, c.id) for c in customers] + [
        (s.username, s.display_name, s.role, None) for s in staff
    ]
    for username, display_name, role, customer_id in entries:
        password = shared_password or generate_password()
        users.append(
            User(
                username=username,
                display_name=display_name,
                role=role.value,
                customer_id=customer_id,
                password_hash=hash_password(password, cost=cost),
            )
        )
        credentials[username] = {
            "role": role.value,
            "customer_id": customer_id,
            "password": None if shared_password else password,
        }
    return SeededUsers(users, credentials)


def write_credentials(path: Path, seeded: SeededUsers, shared_password: bool) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    note = (
        "All users share DEMO_USER_PASSWORD."
        if shared_password
        else "Generated demo passwords. Synthetic, local only; never commit this file."
    )
    path.write_text(
        json.dumps({"note": note, "users": seeded.credentials}, indent=2) + "\n", encoding="utf-8"
    )
    path.chmod(0o600)
