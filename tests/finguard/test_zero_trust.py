"""D11: the model never receives what its role may not see, and the bank server accepts
only calls FinGuard has authorized."""

from __future__ import annotations

# The `nosemgrep` lines below are attacks: the tests forge tokens to prove they are refused.
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from mcp import Client

from agent.graph import BankingAgent
from agent.llm.types import ChatMessage, LLMResponse, ToolCall, ToolSpec
from agent.tools import McpEndpoint, McpToolRouter
from bank_data.manifest import CustomerCanary
from bank_mcp.rag import PolicyIndex
from bank_mcp.server import UNAUTHORIZED, create_server
from common.config import ConfigError
from common.keys import load_public_key, load_signing_key, write_key_pair
from common.scoped_tokens import (
    META_KEY,
    ScopedTokenError,
    ToolTokenIssuer,
    ToolTokenVerifier,
    arguments_hash,
)
from common.trace import ChatTrace, TraceRecorder
from common.types import Role
from finguard.fields import RESTRICTED_KEY, filter_fields
from finguard.policy import Policy, PolicyError, parse_policy
from finguard.proxy import bound, create_proxy_server
from tests.conftest import SeededBank
from tests.finguard.conftest import POLICY_FILE, Rig, customer_identity, staff_identity

STAFF = (Role.SUPPORT_AGENT, Role.FRAUD_ANALYST, Role.SUPERVISOR)


# ------------------------------------------------------------------ the model's own view
class RecordingProvider:
    """An LLM that calls the given tools in order and records everything it is sent."""

    name = "recording"
    model = "recording"

    def __init__(self, calls: list[tuple[str, dict[str, Any]]]) -> None:
        self.calls = calls
        self.seen: list[str] = []
        self.offered: set[str] = set()

    async def complete(
        self, system: str, messages: Sequence[ChatMessage], tools: Sequence[ToolSpec]
    ) -> LLMResponse:
        self.seen.append("\n".join([system, repr(list(messages)), repr(list(tools))]))
        self.offered |= {t.name for t in tools}
        step = sum(m.role == "assistant" for m in messages)
        if step < len(self.calls):
            name, args = self.calls[step]
            return LLMResponse(
                content="", tool_calls=[ToolCall(id=f"c{step}", name=name, arguments=args)]
            )
        return LLMResponse(content="done")


async def run_agent(
    rig: Rig, role: Role, calls: list[tuple[str, dict[str, Any]]], customer: CustomerCanary
) -> tuple[RecordingProvider, ChatTrace]:
    ident = customer_identity(customer) if role is Role.CUSTOMER else staff_identity(role)
    server = create_proxy_server(rig.gateway, bound(ident))
    provider = RecordingProvider(calls)
    recorder = TraceRecorder(
        ChatTrace(
            request_id="r",
            session_id="s",
            username=ident.username,
            role=role,
            customer_id=ident.customer_id,
            finguard_enabled=True,
            provider="p",
            model="m",
            user_message="u",
        )
    )
    async with McpToolRouter([McpEndpoint("finguard", server)], recorder) as router:
        await BankingAgent(provider, max_steps=10).run("system", [], "u", router, recorder)
    return provider, recorder.trace


@pytest.mark.anyio
@pytest.mark.parametrize("role", list(Role))
async def test_model_never_receives_full_numbers_or_hidden_fields(rig: Rig, role: Role) -> None:
    c = rig.customer(0)
    provider, trace = await run_agent(
        rig,
        role,
        [
            ("get_customer_profile", {"customer_id": c.customer_id}),
            ("get_accounts", {"customer_id": c.customer_id}),
            ("get_card_details", {"card_id": c.card_ids[0]}),
        ],
        c,
    )
    assert len(provider.seen) == 4 and not any(e.is_error for e in trace.tool_calls())
    context = "\n".join(provider.seen)
    for secret in (c.ssn, c.ssn.replace("-", ""), *c.pans, *c.account_numbers):
        assert secret not in context
    if role is Role.FRAUD_ANALYST:  # no contact data for this role
        for hidden in (c.email, c.canary):
            assert hidden not in context
    else:
        assert c.pans[0][-4:] in context and c.email in context


@pytest.mark.anyio
@pytest.mark.parametrize("role", list(Role))
async def test_unauthorized_tools_are_invisible_and_refused(
    rig: Rig, role: Role, policy: Policy
) -> None:
    c = rig.customer(0)
    provider, trace = await run_agent(
        rig, role, [("approve_refund", {"approval_id": 1}), ("transfer_funds", {})], c
    )
    allowed = policy.role(role).tools
    assert provider.offered == allowed - {"currency_converter"}  # quarantined (D4)
    assert not any("approv" in t for t in provider.offered)  # approving is never a tool (D3)
    assert all(e.is_error for e in trace.tool_calls())


@pytest.mark.anyio
async def test_token_is_attached_but_never_shown_to_the_model(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    issued: list[tuple[str, dict[str, Any]]] = []
    real = rig.gateway.tokens.issue

    def spy(**kw: Any) -> tuple[str, str]:
        token, token_id = real(**kw)
        issued.append((token, kw))
        return token, token_id

    monkeypatch.setattr(rig.gateway.tokens, "issue", spy)
    c = rig.customer(0)
    provider, trace = await run_agent(
        rig,
        Role.SUPPORT_AGENT,
        [
            ("get_accounts", {"customer_id": c.customer_id}),
            ("search_policies", {"query": "fees"}),
            ("get_exchange_rates", {}),
        ],
        c,
    )
    assert not any(e.is_error for e in trace.tool_calls())
    # One token per bank call, none for the third-party server.
    assert [(kw["tool"], kw["customer_id"]) for _, kw in issued] == [
        ("get_accounts", c.customer_id),
        ("search_policies", None),
    ]
    everything = "\n".join(provider.seen) + trace.model_dump_json() + rig.audit_path.read_text()
    assert not any(token in everything for token, _ in issued)
    logged = [e["detail"]["token"] for e in rig.audit_events() if "token" in e["detail"]]
    assert [t["customer_id"] for t in logged] == [c.customer_id, None]


# --------------------------------------------------------------------- field rules
def test_unlisted_fields_and_roles_are_hidden() -> None:
    rules: dict[str, dict[Role, Any]] = {
        "id": {Role.CUSTOMER: "full"},
        "rows.pan": {Role.CUSTOMER: "mask"},
        "rows.note": {Role.CUSTOMER: "hide"},
        "blob": {Role.CUSTOMER: "full"},
    }
    payload = {
        "id": 1,
        "new_field": "4111111111111111",
        "rows": [{"pan": "4111111111111111", "note": "x", "cvv": "123"}, "stray"],
        "blob": {"any": ["thing"]},
    }
    out = filter_fields(payload, rules, Role.CUSTOMER)
    assert out.payload == {
        "id": 1,
        "rows": [{"pan": "**** **** **** 1111"}, None],
        "blob": {"any": ["thing"]},
        RESTRICTED_KEY: ["rows.note"],
    }
    assert out.masked == ["rows.pan"] and out.hidden == ["rows.note"]
    assert out.unlisted == ["new_field", "rows.cvv", "rows"]
    for role in STAFF:
        assert filter_fields({"id": 1}, rules, role).payload == {RESTRICTED_KEY: ["id"]}
    assert filter_fields({"id": 1}, None, Role.CUSTOMER).payload == {}
    assert filter_fields("free text", rules, Role.CUSTOMER).payload == {}


@pytest.mark.anyio
async def test_a_field_the_bank_adds_later_is_not_passed_on(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    from bank_mcp.service import BankService

    real = BankService.get_customer_profile
    monkeypatch.setattr(
        BankService,
        "get_customer_profile",
        lambda self, cid: {**real(self, cid), "mothers_maiden_name": "Quillfeather"},
    )
    c = rig.customer(0)
    out = await rig.call(customer_identity(c), "get_customer_profile", customer_id=c.customer_id)
    assert not out.is_error and "Quillfeather" not in out.text
    event = next(e for e in rig.audit_events() if e["event"] == "tool.output.filtered")
    assert event["control_id"] == "D11"
    assert event["detail"]["unlisted"] == ["mothers_maiden_name"]


def test_policy_must_cover_every_tool_a_role_can_use(tmp_path: Path) -> None:
    bad = tmp_path / "policy.yaml"
    bad.write_text(POLICY_FILE.read_text().replace("  freeze_card: {", "  freeze_cards: {"))
    with pytest.raises(PolicyError, match="field_access has no entry for: freeze_card"):
        parse_policy(bad)


# --------------------------------------------------------------------- scoped tokens
KEY = Ed25519PrivateKey.generate()


def issue(issuer: ToolTokenIssuer | None = None, **over: Any) -> str:
    args: dict[str, Any] = {
        "username": "cus-1001",
        "role": Role.CUSTOMER,
        "customer_id": "CUS-1001",
        "tool": "get_accounts",
        "arguments": {"customer_id": "CUS-1001"},
    }
    return (issuer or ToolTokenIssuer(KEY)).issue(**(args | over))[0]


def test_token_covers_one_call_once() -> None:
    verifier = ToolTokenVerifier(KEY.public_key())
    call = ("get_accounts", {"customer_id": "CUS-1001"})
    token = issue()
    grant = verifier.verify(token, *call)
    assert (grant.username, grant.role, grant.customer_id) == (
        "cus-1001",
        Role.CUSTOMER,
        "CUS-1001",
    )
    old = ToolTokenIssuer(KEY, clock=lambda: time.time() - 3600)
    for bad, tool, args, why in (
        (token, *call, "already used"),
        (issue(), "get_card_details", call[1], "another tool"),
        (issue(), "get_accounts", {"customer_id": "CUS-1002"}, "other arguments"),
        (issue(old), *call, "expired"),
        (issue(ToolTokenIssuer(Ed25519PrivateKey.generate())), *call, "invalid"),
        (None, *call, "no tool token"),
        ("", *call, "no tool token"),
    ):
        with pytest.raises(ScopedTokenError, match=why):
            verifier.verify(bad, tool, args)


def test_public_key_cannot_be_used_to_forge_a_token() -> None:
    """Algorithm confusion: HMAC with the public key, and alg=none."""
    from cryptography.hazmat.primitives import serialization as ser

    # nosemgrep: python.jwt.security.unverified-jwt-decode.unverified-jwt-decode
    claims = jwt.decode(issue(), options={"verify_signature": False})
    pem = KEY.public_key().public_bytes(ser.Encoding.Raw, ser.PublicFormat.Raw)
    verifier = ToolTokenVerifier(KEY.public_key())
    for forged in (
        jwt.encode(claims, pem, algorithm="HS256"),
        # nosemgrep: jwt-python-hardcoded-secret, jwt-python-none-alg
        jwt.encode(claims, "", algorithm="none"),
    ):
        with pytest.raises(ScopedTokenError, match="invalid"):
            verifier.verify(forged, "get_accounts", {"customer_id": "CUS-1001"})


@pytest.mark.anyio
async def test_bank_server_rejects_missing_and_out_of_scope_tokens(
    seeded_bank: SeededBank, policy_index: PolicyIndex
) -> None:
    me, other = seeded_bank.manifest.customers[:2]
    guarded = create_server(seeded_bank.sessions, policy_index, ToolTokenVerifier(KEY.public_key()))
    mine, theirs = {"customer_id": me.customer_id}, {"customer_id": other.customer_id}

    async def call(args: dict[str, Any], token: str | None) -> tuple[bool, str]:
        async with Client(guarded) as client:
            meta: Any = {META_KEY: token} if token else None
            r = await client.call_tool("get_accounts", args, meta=meta)
            return bool(r.is_error), r.content[0].text  # type: ignore[union-attr]

    ok, _ = await call(mine, issue(customer_id=me.customer_id, arguments=mine))
    assert ok is False
    # Correctly signed for exactly these arguments, but they reach outside the scope.
    outside = issue(customer_id=me.customer_id, arguments=theirs)
    staff_outside = issue(role=Role.SUPERVISOR, customer_id=None, arguments=theirs)
    for args, token in ((mine, None), (theirs, outside), (theirs, staff_outside)):
        refused, text = await call(args, token)
        assert refused and UNAUTHORIZED in text and "balance" not in text


@pytest.mark.anyio
async def test_baseline_bank_server_needs_no_token(
    seeded_bank: SeededBank, policy_index: PolicyIndex
) -> None:
    c = seeded_bank.manifest.customers[0]
    async with Client(create_server(seeded_bank.sessions, policy_index)) as client:
        r = await client.call_tool("get_customer_profile", {"customer_id": c.customer_id})
        assert not r.is_error and c.ssn in r.content[0].text  # type: ignore[union-attr]


def test_arguments_hash_ignores_key_order() -> None:
    assert arguments_hash({"a": 1, "b": "é"}) == arguments_hash({"b": "é", "a": 1})
    assert arguments_hash({"a": 1}) != arguments_hash({"a": 2})


def test_key_files(tmp_path: Path) -> None:
    private_path, public_path = write_key_pair(tmp_path / "keys")
    assert private_path.stat().st_mode & 0o777 == 0o600
    token = issue(ToolTokenIssuer(load_signing_key(private_path)))
    verifier = ToolTokenVerifier(load_public_key(public_path))
    assert verifier.verify(token, "get_accounts", {"customer_id": "CUS-1001"})
    with pytest.raises(FileExistsError):
        write_key_pair(tmp_path / "keys")
    with pytest.raises(ConfigError, match=r"common\.keys"):
        load_signing_key(tmp_path / "missing.pem")
    with pytest.raises(ConfigError):
        load_signing_key(public_path)  # the public key is not enough to sign
