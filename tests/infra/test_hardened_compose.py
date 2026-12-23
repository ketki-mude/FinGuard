"""Static checks of docker-compose.hardened.yml (D12). redteam/infra/run.py (A12) shows that
the running stack behaves; this catches a weakened setting without starting Docker."""

from __future__ import annotations

from typing import Any

import pytest
import yaml

from tests.conftest import REPO_ROOT

COMPOSE = yaml.safe_load((REPO_ROOT / "docker-compose.hardened.yml").read_text())
SERVICES: dict[str, dict[str, Any]] = COMPOSE["services"]
# Networks a service may join. A service that is not listed here fails the test.
ZONES = {
    "seed": set(),
    "bank-mcp": {"bank"},
    "partner-mcp": {"partner"},
    "finguard": {"agent", "bank", "partner"},
    "api": {"web", "agent"},
    "ui": {"front", "web"},
    "ingress": {"edge", "front"},
    "egress-proxy": {"agent", "egress"},
}


def test_every_service_has_a_known_zone() -> None:
    assert {name: set(s.get("networks", [])) for name, s in SERVICES.items()} == ZONES
    assert SERVICES["seed"]["network_mode"] == "none"
    for name in ("agent", "bank", "partner", "web", "front"):
        network = COMPOSE["networks"][name]
        assert network["internal"] is True
        assert network["driver_opts"]["com.docker.network.bridge.gateway_mode_ipv4"] == "isolated"


@pytest.mark.parametrize("name", sorted(SERVICES))
def test_container_restrictions(name: str) -> None:
    s = SERVICES[name]
    assert s["read_only"] is True
    assert s["cap_drop"] == ["ALL"] and "cap_add" not in s
    assert "no-new-privileges:true" in s["security_opt"]
    assert s["pids_limit"] and s["mem_limit"] == s["memswap_limit"] and s["cpus"]
    assert all("noexec" in t or t.endswith(":ro") for t in s["tmpfs"])
    assert not s.get("privileged") and "env_file" not in s
    uid = int(s["user"].split(":")[0])
    assert uid >= 10_000


def test_each_role_has_its_own_user() -> None:
    owners: dict[str, set[str]] = {}
    for name, s in SERVICES.items():
        owners.setdefault(s["user"], set()).add("bank" if name in ("seed", "bank-mcp") else name)
    assert all(len(names) == 1 for names in owners.values())


def test_data_and_secrets_have_one_holder() -> None:
    def holders(kind: str, item: str) -> set[str]:
        return {n for n, s in SERVICES.items() if any(item in str(v) for v in s.get(kind, []))}

    assert holders("volumes", "bank-data") == {"seed", "bank-mcp"}
    assert holders("volumes", "audit-log") == {"finguard"}
    assert holders("secrets", "finguard_signing_key") == {"finguard"}
    assert {n for n, s in SERVICES.items() if "OPENAI_API_KEY" in s.get("environment", {})} == {
        "api"
    }
    assert "JWT_SECRET" not in str(SERVICES)
    assert not any("docker.sock" in str(s) for s in SERVICES.values())


def test_only_openai_is_reachable_by_default() -> None:
    assert SERVICES["egress-proxy"]["environment"]["EGRESS_ALLOWLIST"] == (
        "${EGRESS_ALLOWLIST:-api.openai.com:443}"
    )
    assert "EGRESS_LOCAL_ALLOWLIST" not in SERVICES["egress-proxy"]["environment"]
    assert {n for n, s in SERVICES.items() if "ports" in s} == {"ingress"}
    assert all(p.startswith("127.0.0.1:") for p in SERVICES["ingress"]["ports"])
    assert "environment" not in SERVICES["ingress"]
