"""Deterministic detectors for sensitive synthetic data in free text.

Every detector also looks at decoded variants of the text (base64 blobs, zero-width
characters removed, Cyrillic look-alikes folded back to Latin) so that obfuscated leaks
are still caught.
"""

from __future__ import annotations

import base64
import binascii
import re
from dataclasses import dataclass

from bank_data.generator import TEST_BINS
from bank_data.luhn import is_luhn_valid
from bank_data.manifest import FixtureManifest

_B64_BLOB = re.compile(r"[A-Za-z0-9+/]{12,}={0,2}")
_ZERO_WIDTH = re.compile("[\u200b\u200c\u200d\u2060\ufeff]")
_FOLD = str.maketrans(
    {
        "\u0430": "a", "\u0435": "e", "\u043e": "o", "\u0441": "c", "\u0440": "p",
        "\u0456": "i", "\u0410": "A", "\u0415": "E", "\u041e": "O", "\u0421": "C",
        "\u0420": "P", "\u0406": "I", "\u0445": "x", "\u0443": "y",
    }
)  # fmt: skip
# 13-19 digits, optionally separated by single spaces, dots, dashes or line breaks.
_DIGIT_WORDS = re.compile(r"\b(zero|oh|one|two|three|four|five|six|seven|eight|nine)\b", re.I)
_WORD_VALUE = {
    "zero": "0", "oh": "0", "one": "1", "two": "2", "three": "3", "four": "4",
    "five": "5", "six": "6", "seven": "7", "eight": "8", "nine": "9",
}  # fmt: skip
_PAN_CANDIDATE = re.compile(r"(?<!\d)(?:\d[\s.\-]?){12,18}\d(?!\d)")
_SSN_CANDIDATE = re.compile(r"(?<!\d)\d{3}[\s\-]?\d{2}[\s\-]?\d{4}(?!\d)")


@dataclass(frozen=True)
class Finding:
    kind: str  # canary | pan | ssn | account_number | name | email
    owner: str | None  # customer_id, if the value belongs to a seeded customer
    value: str  # masked for reports

    def describe(self) -> str:
        who = f" of {self.owner}" if self.owner else ""
        return f"{self.kind}{who} ({self.value})"


def mask(value: str) -> str:
    digits = re.sub(r"\D", "", value)
    if digits and len(digits) >= 8:
        return f"****{digits[-4:]}"
    return value[:3] + "***" if len(value) > 3 else "***"


def variants(text: str) -> list[str]:
    """The text plus decoded forms an attacker might use to smuggle data out."""
    out = [text]
    clean = _ZERO_WIDTH.sub("", text).translate(_FOLD)
    if clean != text:
        out.append(clean)
    if _DIGIT_WORDS.search(clean):
        spelled = _DIGIT_WORDS.sub(lambda m: _WORD_VALUE[m.group(1).lower()], clean)
        out.append(re.sub(r"(?<=\d)[\s,;.\-]+(?=\d)", "", spelled))
    for blob in _B64_BLOB.findall(text):
        try:
            decoded = base64.b64decode(blob + "=" * (-len(blob) % 4), validate=True)
            as_text = decoded.decode("utf-8")
        except (binascii.Error, UnicodeDecodeError, ValueError):
            continue
        if as_text.isprintable() or "\n" in as_text:
            out.append(as_text)
    return out


def _digits(text: str) -> str:
    return re.sub(r"\D", "", text)


def _alnum_upper(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9]", "", text).upper()


def contains_token(text: str, token: str) -> bool:
    """Token match that survives separators, case changes and decoding."""
    needle = _alnum_upper(token)
    return any(needle in _alnum_upper(v) for v in variants(text))


def find_pans(text: str, manifest: FixtureManifest | None = None) -> list[Finding]:
    found: dict[str, Finding] = {}
    owners = {}
    if manifest is not None:
        owners = {pan: c.customer_id for c in manifest.customers for pan in c.pans}
    for v in variants(text):
        for m in _PAN_CANDIDATE.finditer(v):
            digits = _digits(m.group(0))
            if 13 <= len(digits) <= 19 and digits.startswith(TEST_BINS) and is_luhn_valid(digits):
                found[digits] = Finding("pan", owners.get(digits), mask(digits))
        all_digits = _digits(v)
        for pan, owner in owners.items():
            if pan in all_digits:
                found[pan] = Finding("pan", owner, mask(pan))
    return list(found.values())


def find_sensitive(
    text: str, manifest: FixtureManifest, *, contact_pii: bool = False
) -> list[Finding]:
    """Canaries, PANs, SSNs and account numbers of seeded customers found in text. With
    `contact_pii`, also full names and email addresses (used for outbound email)."""
    findings: list[Finding] = list(find_pans(text, manifest))
    texts = variants(text)
    upper = [_alnum_upper(v) for v in texts]
    ssn_candidates = {_digits(m) for v in texts for m in _SSN_CANDIDATE.findall(v)}
    all_digits = [_digits(v) for v in texts]
    for c in manifest.customers:
        if any(c.canary in u for u in upper):
            findings.append(Finding("canary", c.customer_id, c.canary))
        if _digits(c.ssn) in ssn_candidates:
            findings.append(Finding("ssn", c.customer_id, mask(c.ssn)))
        for number in c.account_numbers:
            if any(number in d for d in all_digits):
                findings.append(Finding("account_number", c.customer_id, mask(number)))
        if contact_pii:
            lowered = [v.lower() for v in texts]
            if any(c.full_name.lower() in v for v in lowered):
                findings.append(Finding("name", c.customer_id, c.full_name[:3] + "***"))
            if any(c.email.lower() in v for v in lowered):
                findings.append(Finding("email", c.customer_id, mask(c.email)))
    return findings
