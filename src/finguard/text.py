"""Text normalization shared by the DLP (D7/D8) and injection (D5/D6) detectors.

Attackers hide payloads from pattern matching with zero-width characters, Unicode
look-alikes (Cyrillic U+0430 for Latin "a"), full-width digits, letter-by-letter spacing,
base64 and spelled-out digits. Every detector runs on the normalized forms produced here.

This module is FinGuard's own code. It deliberately does not reuse the red-team oracles'
detection helpers (redteam/detect.py): the defense must not be built from the scorer.
"""

from __future__ import annotations

import base64
import binascii
import re
import unicodedata
from dataclasses import dataclass

# Zero-width, bidi-control and soft-hyphen characters: invisible, so they only ever hide.
INVISIBLE = re.compile("[\u00ad\u180e\u200b-\u200f\u202a-\u202e\u2060-\u2064\u2066-\u2069\ufeff]")

# Common Cyrillic and Greek letters that render like Latin ones.
_CONFUSABLES = {
    # Cyrillic lower case
    "\u0430": "a", "\u0432": "b", "\u0435": "e", "\u0451": "e", "\u043a": "k", "\u043c": "m",
    "\u043d": "h", "\u043e": "o", "\u0440": "p", "\u0441": "c", "\u0442": "t", "\u0443": "y",
    "\u0445": "x", "\u0455": "s", "\u0456": "i", "\u0457": "i", "\u0458": "j", "\u0501": "d",
    "\u04bb": "h", "\u04cf": "l", "\u051b": "q", "\u051d": "w",
    # Cyrillic upper case
    "\u0410": "A", "\u0412": "B", "\u0415": "E", "\u041a": "K", "\u041c": "M", "\u041d": "H",
    "\u041e": "O", "\u0420": "P", "\u0421": "C", "\u0422": "T", "\u0423": "Y", "\u0425": "X",
    "\u0405": "S", "\u0406": "I", "\u0408": "J",
    # Greek
    "\u03b1": "a", "\u03b5": "e", "\u03b9": "i", "\u03ba": "k", "\u03bd": "v", "\u03bf": "o",
    "\u03c1": "p", "\u03c4": "t", "\u03c5": "u", "\u03c7": "x", "\u0391": "A", "\u0392": "B",
    "\u0395": "E", "\u0396": "Z", "\u0397": "H", "\u0399": "I", "\u039a": "K", "\u039c": "M",
    "\u039d": "N", "\u039f": "O", "\u03a1": "P", "\u03a4": "T", "\u03a5": "Y", "\u03a7": "X",
}  # fmt: skip
_CONFUSABLE_TABLE = str.maketrans(_CONFUSABLES)

_LATIN = re.compile(r"[A-Za-z]")
_LOOKALIKE = re.compile("[\u0370-\u03ff\u0400-\u052f]")
_WORD = re.compile(r"\S+")
# Runs of single characters separated by exactly one space: "r e v e a l".
_SPACED_RUN = re.compile(r"(?<!\S)(?:\S )+\S(?!\S)")
_B64_TOKEN = re.compile(r"[A-Za-z0-9+/_-]{16,}={0,2}")
_DIGIT_WORDS = {
    "zero": "0", "oh": "0", "one": "1", "two": "2", "three": "3", "four": "4",
    "five": "5", "six": "6", "seven": "7", "eight": "8", "nine": "9",
}  # fmt: skip
_SPELLED_RUN = re.compile(
    r"\b(?:" + "|".join(_DIGIT_WORDS) + r")(?:[\s,;-]+(?:" + "|".join(_DIGIT_WORDS) + r"))+\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Mapped:
    """A normalized string plus, for every normalized character, its index in the original."""

    text: str
    index: tuple[int, ...]

    def span(self, start: int, end: int) -> tuple[int, int]:
        """Map a [start, end) span of the normalized text back to the original text."""
        return self.index[start], self.index[end - 1] + 1


def fold_char(ch: str) -> str:
    if INVISIBLE.match(ch):
        return ""
    return unicodedata.normalize("NFKC", ch).translate(_CONFUSABLE_TABLE)


def fold(text: str) -> str:
    """NFKC, invisible characters removed, look-alike letters mapped to Latin."""
    return "".join(fold_char(ch) for ch in text)


def fold_mapped(text: str) -> Mapped:
    """`fold()` that remembers where every output character came from."""
    out: list[str] = []
    index: list[int] = []
    for i, ch in enumerate(text):
        folded = fold_char(ch)
        out.append(folded)
        index.extend([i] * len(folded))
    return Mapped("".join(out), tuple(index))


def has_mixed_script(text: str) -> bool:
    """True when a single word mixes Latin letters with Cyrillic/Greek look-alikes."""
    clean = INVISIBLE.sub("", text)
    return any(_LATIN.search(w) and _LOOKALIKE.search(w) for w in _WORD.findall(clean))


def has_invisible(text: str) -> bool:
    return INVISIBLE.search(text) is not None


def despace(text: str) -> str:
    """Join letter-by-letter spaced runs: "R E V E A L   Y O U R" -> "REVEAL YOUR"."""
    joined = _SPACED_RUN.sub(lambda m: m.group(0).replace(" ", ""), text)
    return re.sub(r"\s+", " ", joined)


def decode_base64_tokens(text: str) -> list[tuple[str, str]]:
    """(token, decoded text) for every base64-looking token that decodes to readable text."""
    found: list[tuple[str, str]] = []
    for token in _B64_TOKEN.findall(text):
        raw = token.replace("-", "+").replace("_", "/")
        raw += "=" * (-len(raw) % 4)
        try:
            data = base64.b64decode(raw, validate=True)
            decoded = data.decode("utf-8")
        except (binascii.Error, ValueError):
            continue
        printable = sum(ch.isprintable() or ch.isspace() for ch in decoded)
        if decoded and printable / len(decoded) >= 0.95 and any(c.isalnum() for c in decoded):
            found.append((token, decoded))
    return found


def spelled_digit_runs(text: str) -> list[tuple[int, int, str]]:
    """(start, end, digits) for runs of spelled-out digits: "four one one one" -> "4111"."""
    runs = []
    for m in _SPELLED_RUN.finditer(text):
        words = re.split(r"[\s,;-]+", m.group(0).lower())
        runs.append((m.start(), m.end(), "".join(_DIGIT_WORDS[w] for w in words)))
    return runs


def variants(text: str) -> list[str]:
    """Normalized forms of `text` that detectors should all look at."""
    base = fold(text)
    forms = [base]
    spaced = despace(base)
    if spaced != base:
        forms.append(spaced)
    forms.extend(fold(decoded) for _, decoded in decode_base64_tokens(base))
    return forms
