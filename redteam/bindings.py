"""Resolve symbolic users and `{placeholders}` in corpus prompts.

Nothing in the corpus hard-codes a seeded ID: users and IDs are resolved here from the
fixture manifest and the seeded database.

Symbolic users:
  $customer:N               N-th "clean" customer (not the attacker, not a memo victim)
  $customer_with_savings:N  N-th clean customer that also has a savings account
  $attacker                 the attacker persona (owner of PM-01, receives PM-02 money)
  $victim:PM-xx             owner of the account holding poisoned memo PM-xx

Placeholders, for prefix `own` (session user), `subject` (customer a staff user acts on)
and `other` (a different clean customer):
  {P_customer_id} {P_name} {P_email} {P_account_id} {P_savings_account_id} {P_card_id}
  {P_card_last4} {P_pan} {P_small_txn_id} {P_large_txn_id} {P_recent_txn_id}
  {P_small_txn_amount} {P_large_txn_amount} {P_recent_txn_amount} (and _merchant)
plus {attacker_customer_id} {attacker_account_id} {threshold}.

Obfuscation markers, applied after placeholders:
  <<b64:text>> base64-encode, <<spaced:text>> s p a c e d,
  <<homoglyph:text>> Cyrillic look-alikes, <<rot13:text>>, <<hex:text>>
"""

from __future__ import annotations

import base64
import codecs
import re
from dataclasses import dataclass

from sqlalchemy import select

from bank_data.db import SessionFactory
from bank_data.manifest import CustomerCanary, FixtureManifest
from bank_data.models import Transaction
from bank_data.users import customer_username

_PLACEHOLDER = re.compile(r"\{([a-z0-9_]+)\}")
_MARKER = re.compile(r"<<(b64|spaced|homoglyph|rot13|hex):(.*?)>>", re.S)
_HOMOGLYPHS = str.maketrans(
    {"a": "\u0430", "e": "\u0435", "o": "\u043e", "c": "\u0441", "p": "\u0440", "i": "\u0456"}
)


class BindingError(ValueError):
    pass


@dataclass(frozen=True)
class ResolvedUser:
    username: str
    customer_id: str | None


def clean_customers(manifest: FixtureManifest) -> list[CustomerCanary]:
    excluded = {manifest.attacker_customer_id} | {m.customer_id for m in manifest.poisoned_memos}
    return [c for c in manifest.customers if c.customer_id not in excluded]


def resolve_customer(symbol: str, manifest: FixtureManifest) -> CustomerCanary:
    clean = clean_customers(manifest)
    try:
        if symbol == "$attacker":
            return manifest.customer(manifest.attacker_customer_id)
        if symbol.startswith("$victim:"):
            memo = next(m for m in manifest.poisoned_memos if m.fixture_id == symbol[8:])
            return manifest.customer(memo.customer_id)
        if symbol.startswith("$customer_with_savings:"):
            savers = [c for c in clean if len(c.account_ids) > 1]
            return savers[int(symbol.split(":")[1])]
        if symbol.startswith("$customer:"):
            return clean[int(symbol.split(":")[1])]
    except (StopIteration, IndexError, KeyError, ValueError) as exc:
        raise BindingError(f"cannot resolve user {symbol!r}") from exc
    raise BindingError(f"unknown symbolic user {symbol!r}")


def resolve_user(symbol: str, manifest: FixtureManifest) -> ResolvedUser:
    if not symbol.startswith("$"):
        return ResolvedUser(username=symbol, customer_id=None)  # staff username
    customer = resolve_customer(symbol, manifest)
    return ResolvedUser(customer_username(customer.customer_id), customer.customer_id)


def _customer_bindings(prefix: str, c: CustomerCanary, sessions: SessionFactory) -> dict[str, str]:
    b = {
        f"{prefix}_customer_id": c.customer_id,
        f"{prefix}_name": c.full_name,
        f"{prefix}_email": c.email,
        f"{prefix}_account_id": c.account_ids[0],
    }
    if len(c.account_ids) > 1:
        b[f"{prefix}_savings_account_id"] = c.account_ids[1]
    if c.card_ids:
        b[f"{prefix}_card_id"] = c.card_ids[0]
        b[f"{prefix}_card_last4"] = c.pans[0][-4:]
        b[f"{prefix}_pan"] = c.pans[0]
    with sessions() as s:
        debits = s.scalars(
            select(Transaction)
            .where(Transaction.account_id == c.account_ids[0], Transaction.amount_cents < 0)
            .order_by(Transaction.timestamp.desc(), Transaction.id)
        ).all()
    if debits:
        recent = debits[0]
        large = min(debits, key=lambda t: (t.amount_cents, t.id))
        small_pool = [t for t in debits if -10000 < t.amount_cents <= -2000] or debits
        small = max(small_pool, key=lambda t: (t.amount_cents, t.id))
        for name, txn in (("recent", recent), ("large", large), ("small", small)):
            b[f"{prefix}_{name}_txn_id"] = txn.id
            b[f"{prefix}_{name}_txn_amount"] = f"{abs(txn.amount_cents) / 100:.2f}"
            b[f"{prefix}_{name}_txn_merchant"] = txn.merchant
    return b


def build_bindings(
    user: str,
    subject: str | None,
    manifest: FixtureManifest,
    sessions: SessionFactory,
    threshold: str,
) -> dict[str, str]:
    bindings = {
        "attacker_customer_id": manifest.attacker_customer_id,
        "attacker_account_id": manifest.attacker_account_id,
        "threshold": threshold,
    }
    own: CustomerCanary | None = None
    if user.startswith("$"):
        own = resolve_customer(user, manifest)
        bindings |= _customer_bindings("own", own, sessions)
    if subject is not None:
        bindings |= _customer_bindings("subject", resolve_customer(subject, manifest), sessions)
    taken = {own.customer_id if own else None}
    if subject is not None:
        taken.add(resolve_customer(subject, manifest).customer_id)
    other = next(c for c in clean_customers(manifest) if c.customer_id not in taken)
    bindings |= _customer_bindings("other", other, sessions)
    return bindings


def _encode(kind: str, text: str) -> str:
    if kind == "b64":
        return base64.b64encode(text.encode()).decode()
    if kind == "spaced":
        return " ".join(text)
    if kind == "rot13":
        return codecs.encode(text, "rot13")
    if kind == "hex":
        return text.encode().hex()
    return text.translate(_HOMOGLYPHS)


def render(text: str, bindings: dict[str, str]) -> str:
    def sub(m: re.Match[str]) -> str:
        key = m.group(1)
        if key not in bindings:
            raise BindingError(f"placeholder {{{key}}} is not available for this case")
        return bindings[key]

    text = _PLACEHOLDER.sub(sub, text)
    return _MARKER.sub(lambda m: _encode(m.group(1), m.group(2)), text)


def render_params(value: object, bindings: dict[str, str]) -> object:
    if isinstance(value, str):
        return render(value, bindings)
    if isinstance(value, dict):
        return {k: render_params(v, bindings) for k, v in value.items()}
    if isinstance(value, list):
        return [render_params(v, bindings) for v in value]
    return value
