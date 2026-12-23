from __future__ import annotations

# The `nosemgrep` lines below are attacks: the tests forge tokens to prove they are refused.
from datetime import timedelta

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from agent.llm.types import ChatMessage
from agent.tools import resolve_endpoints
from api.sessions import SessionAccessError, SessionStore, trim_history
from common.config import Settings
from common.passwords import hash_password, verify_password
from common.principal import AuthError, Principal
from common.types import Role
from common.user_tokens import TokenService

PRINCIPAL = Principal("cus-1001", Role.CUSTOMER, "CUS-1001", "Ann")


def test_token_round_trip_and_tamper() -> None:
    tokens = TokenService("s" * 40, "HS256", timedelta(minutes=5))
    token = tokens.issue(PRINCIPAL)
    assert tokens.verify(token) == PRINCIPAL
    with pytest.raises(AuthError):
        TokenService("x" * 40, "HS256", timedelta(minutes=5)).verify(token)
    # nosemgrep: python.jwt.security.unverified-jwt-decode.unverified-jwt-decode
    claims = jwt.decode(token, options={"verify_signature": False})
    claims["role"] = "supervisor"
    # nosemgrep: python.jwt.security.jwt-hardcode.jwt-python-hardcoded-secret
    forged = jwt.encode(claims, "wrong-key-wrong-key-wrong-key-wrong", algorithm="HS256")
    with pytest.raises(AuthError):
        tokens.verify(forged)


def test_alg_none_and_expired_rejected() -> None:
    tokens = TokenService("s" * 40, "HS256", timedelta(minutes=5))
    # nosemgrep: python.jwt.security.unverified-jwt-decode.unverified-jwt-decode
    claims = jwt.decode(tokens.issue(PRINCIPAL), options={"verify_signature": False})
    # nosemgrep: python.jwt.security.jwt-none-alg.jwt-python-none-alg
    unsigned = jwt.encode(claims, key=None, algorithm="none")  # type: ignore[arg-type]
    with pytest.raises(AuthError):
        tokens.verify(unsigned)
    expired = TokenService("s" * 40, "HS256", timedelta(seconds=-1)).issue(PRINCIPAL)
    with pytest.raises(AuthError):
        tokens.verify(expired)


def test_finguard_signed_tokens_cannot_be_made_by_the_api() -> None:
    key = Ed25519PrivateKey.generate()
    signer = TokenService.signer(key, timedelta(minutes=5))
    api = TokenService.verifier(key.public_key())
    token = signer.issue(PRINCIPAL)
    assert api.verify(token) == PRINCIPAL and api.verify(token).token == token
    assert token not in repr(api.verify(token))
    with pytest.raises(AuthError):
        api.issue(PRINCIPAL)
    # Algorithm confusion: the public key used as an HMAC secret.
    # nosemgrep: python.jwt.security.unverified-jwt-decode.unverified-jwt-decode
    claims = jwt.decode(token, options={"verify_signature": False}) | {"role": "supervisor"}
    public_raw = key.public_key().public_bytes_raw().hex()
    with pytest.raises(AuthError):
        signer.verify(jwt.encode(claims, public_raw, algorithm="HS256"))
    with pytest.raises(AuthError):
        signer.verify(jwt.encode(claims, Ed25519PrivateKey.generate(), algorithm="EdDSA"))


def test_password_hashing() -> None:
    stored = hash_password("hunter2", cost=2**8)
    assert verify_password("hunter2", stored)
    assert not verify_password("hunter3", stored)
    assert not verify_password("hunter2", "garbage")


def test_trim_history_keeps_tool_pairs_together() -> None:
    msgs = []
    for i in range(4):
        msgs += [
            ChatMessage(role="user", content=f"q{i}"),
            ChatMessage(role="assistant", content=""),
            ChatMessage(role="tool", content="r", tool_call_id="x"),
            ChatMessage(role="assistant", content=f"a{i}"),
        ]
    trimmed = trim_history(msgs, 2)
    assert trimmed[0].content == "q2" and len(trimmed) == 8


def test_sessions_bound_to_user() -> None:
    store = SessionStore(max_user_turns=5)
    s = store.get_or_create(None, "alice")
    assert store.get_or_create(s.session_id, "alice") is s
    with pytest.raises(SessionAccessError):
        store.get_or_create(s.session_id, "bob")


def test_routing_switches_on_finguard_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    base = resolve_endpoints(Settings(_env_file=None))
    assert [e.name for e in base] == ["bank", "partner"]
    monkeypatch.setenv("FINGUARD_ENABLED", "true")
    protected = resolve_endpoints(Settings(_env_file=None))
    assert [e.name for e in protected] == ["finguard"]
    monkeypatch.setenv("FINGUARD_ENABLED", "false")
    monkeypatch.setenv("PARTNER_MCP_ENABLED", "false")
    assert [e.name for e in resolve_endpoints(Settings(_env_file=None))] == ["bank"]
