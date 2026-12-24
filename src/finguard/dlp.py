"""D7 data loss prevention: find and mask card numbers, SSNs and bank account numbers.

Custom recognizers (always on):
  PAN             13-19 digits, Luhn-valid, optional space/dash separators
  SSN             ddd-dd-dddd / ddd dd dddd, or 9 plain digits that are not a routing number
  ROUTING_NUMBER  9 plain digits with a valid ABA check digit (public; allowed by default)
  ACCOUNT_NUMBER  10-17 digits that are not a PAN or a phone number

Bypass handling: digits are matched on the folded text (full-width digits, zero-width
characters and look-alikes removed), spelled-out digit runs ("four one one one ...") and
base64 tokens are decoded and scanned too.

Microsoft Presidio can add its recognizers (CREDIT_CARD, US_SSN, US_BANK_NUMBER,
ABA_ROUTING_NUMBER) on top, behind DLP_PRESIDIO_ENABLED; see `presidio_recognizer()`.
"""

from __future__ import annotations

import logging
import re
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

from bank_data.luhn import is_aba_valid, is_luhn_valid
from common.logging import get_logger
from finguard.policy import Action, Entity
from finguard.text import decode_base64_tokens, fold_mapped, spelled_digit_runs

log = get_logger(__name__)

ENTITIES: tuple[Entity, ...] = ("PAN", "SSN", "ACCOUNT_NUMBER", "ROUTING_NUMBER")

# A run of digits with optional single space/dash separators. Each run is split into
# digit groups and every span of consecutive groups is classified, so "PAN SSN" written
# side by side yields two findings instead of one unclassifiable 25-digit run.
_DIGIT_RUN = re.compile(r"(?<!\d)\d(?:[ \-]?\d)*(?!\d)")
_GROUP = re.compile(r"\d+")
_SSN_FORMAT = re.compile(r"^\d{3}([ \-])\d{2}\1\d{4}$")
# US numbers, with or without the leading country code ("1-800-555-0199").
_PHONE_FORMAT = re.compile(r"^(?:1[ \-])?\d{3}[ \-]\d{3}[ \-]\d{4}$")
_SSN_CONTEXT = re.compile(r"\b(ssn|social\s+security|tax\s*id|tin)\b", re.IGNORECASE)


@dataclass(frozen=True)
class Finding:
    entity: Entity
    start: int
    end: int
    last4: str
    source: str = "regex"  # regex | spelled | base64 | presidio


class Recognizer(Protocol):
    def find(self, text: str) -> list[Finding]: ...


def classify_digits(digits: str, raw: str, context: str = "") -> Entity | None:
    n = len(digits)
    if 13 <= n <= 19 and is_luhn_valid(digits):
        return "PAN"
    if n == 9:
        if _SSN_FORMAT.match(raw):
            return "SSN"
        if raw.isdigit() and is_aba_valid(digits) and not _SSN_CONTEXT.search(context):
            return "ROUTING_NUMBER"
        if raw.isdigit():
            return "SSN"
        return None
    if 10 <= n <= 17 and not _PHONE_FORMAT.match(raw):
        return "ACCOUNT_NUMBER"
    return None


def _glued(text: str, start: int, end: int) -> int:
    """How many letters/digits are attached directly to the span on either side."""
    left = start
    while left > 0 and text[left - 1].isalnum():
        left -= 1
    right = end
    while right < len(text) and text[right].isalnum():
        right += 1
    return (start - left) + (right - end)


def _clean_boundary(text: str, start: int, end: int) -> bool:
    """Not glued to letters or an ID prefix such as "TXN-" (PANs are exempt: see below)."""
    before = text[start - 1] if start > 0 else " "
    after = text[end] if end < len(text) else " "
    return not (before.isalnum() or before == "-" or after.isalnum())


_WEIGHT: dict[str, float] = {"PAN": 2.0, "SSN": 2.0, "ACCOUNT_NUMBER": 1.0, "ROUTING_NUMBER": 0.5}


def digit_findings(norm: str) -> list[tuple[Entity, int, int, str]]:
    """(entity, start, end, digits) in `norm`, non-overlapping.

    Within a run, every span of consecutive digit groups is classified, then a small
    dynamic program picks the non-overlapping spans that cover the most sensitive digits
    (PAN and SSN weigh most). So "4111111111111111 912-34-5678" is a PAN plus an SSN,
    not one 19-digit number that happens to pass the Luhn check.

    PANs are found even when glued to a few letters ("X4111..."), because a Luhn-valid
    13-19 digit run is rare by chance; the other entities need clean boundaries so record
    IDs like "TXN-1234567890" are not mistaken for account numbers. Digit runs embedded in
    long identifiers (hashes, UUIDs) are ignored.
    """
    found: list[tuple[Entity, int, int, str]] = []
    for run in _DIGIT_RUN.finditer(norm):
        groups = [
            (run.start() + g.start(), run.start() + g.end(), g.group())
            for g in _GROUP.finditer(run.group())
        ]
        n = len(groups)
        options: dict[int, list[tuple[int, Entity, str]]] = {i: [] for i in range(n)}
        for i in range(n):
            digits = ""
            for j in range(i, n):
                digits += groups[j][2]
                if len(digits) > 19:
                    break
                start, end = groups[i][0], groups[j][1]
                context = norm[max(0, start - 40) : start]
                entity = classify_digits(digits, norm[start:end], context)
                if entity is None or (entity != "PAN" and not _clean_boundary(norm, start, end)):
                    continue
                if _glued(norm, start, end) >= 6:  # inside a hash, UUID or other identifier
                    continue
                options[i].append((j, entity, digits))
        # best[i]: (score, picks) for groups i..n-1
        best: list[tuple[float, list[tuple[int, int, Entity, str]]]] = [(0.0, [])] * (n + 1)
        for i in range(n - 1, -1, -1):
            best_i = best[i + 1]
            for j, entity, digits in options[i]:
                score = best[j + 1][0] + _WEIGHT[entity] * len(digits)
                if score > best_i[0]:
                    best_i = (score, [(i, j, entity, digits), *best[j + 1][1]])
            best[i] = best_i
        for i, j, entity, digits in best[0][1]:
            found.append((entity, groups[i][0], groups[j][1], digits))
    return found


class RegexRecognizer:
    """The custom recognizers above, with the normalization-based bypass handling."""

    def find(self, text: str) -> list[Finding]:
        mapped = fold_mapped(text)
        norm = mapped.text
        findings: list[Finding] = []
        for entity, s, e, digits in digit_findings(norm):
            start, end = mapped.span(s, e)
            findings.append(Finding(entity, start, end, digits[-4:]))
        for s, e, digits in spelled_digit_runs(norm):
            spelled = classify_digits(digits, digits, norm[max(0, s - 40) : s])
            if spelled is not None and spelled != "ROUTING_NUMBER":
                start, end = mapped.span(s, e)
                findings.append(Finding(spelled, start, end, digits[-4:], "spelled"))
        for token, decoded in decode_base64_tokens(norm):
            inner = self.find(decoded) if len(decoded) < 4096 else []
            sensitive = [f for f in inner if f.entity != "ROUTING_NUMBER"]
            if sensitive:
                pos = norm.find(token)
                while pos != -1:
                    start, end = mapped.span(pos, pos + len(token))
                    findings.append(
                        Finding(sensitive[0].entity, start, end, sensitive[0].last4, "base64")
                    )
                    pos = norm.find(token, pos + len(token))
        return findings


def mask(entity: Entity, last4: str) -> str:
    if entity == "PAN":
        return f"**** **** **** {last4}"
    if entity == "SSN":
        return f"***-**-{last4}"
    if entity == "ACCOUNT_NUMBER":
        return f"********{last4}"
    return f"*****{last4}"


@dataclass(frozen=True)
class Redaction:
    text: str
    counts: Mapping[str, int] = field(default_factory=dict)
    blocked: frozenset[str] = frozenset()

    @property
    def changed(self) -> bool:
        return bool(self.counts)


def _merge(findings: list[Finding]) -> list[Finding]:
    """Drop findings that overlap an earlier, longer one."""
    kept: list[Finding] = []
    for f in sorted(findings, key=lambda f: (f.start, -(f.end - f.start))):
        if kept and f.start < kept[-1].end:
            continue
        kept.append(f)
    return kept


class Dlp:
    def __init__(self, recognizers: Sequence[Recognizer] | None = None) -> None:
        self._recognizers: list[Recognizer] = list(recognizers or [RegexRecognizer()])

    def scan(self, text: str) -> list[Finding]:
        found: list[Finding] = []
        for r in self._recognizers:
            found.extend(r.find(text))
        return _merge(found)

    def contains(self, text: str, entities: frozenset[str] | set[str]) -> list[Finding]:
        return [f for f in self.scan(text) if f.entity in entities]

    def redact(self, text: str, actions: Mapping[Entity, Action]) -> Redaction:
        if not text or not any(ch.isdigit() or ch.isalpha() for ch in text):
            return Redaction(text)
        counts: Counter[str] = Counter()
        blocked: set[str] = set()
        out: list[str] = []
        pos = 0
        for f in self.scan(text):
            action = actions.get(f.entity, "allow")
            if action == "allow":
                continue
            out.append(text[pos : f.start])
            if action == "block":
                out.append(f"[REDACTED {f.entity}]")
                blocked.add(f.entity)
            else:
                out.append(mask(f.entity, f.last4))
            counts[f.entity] += 1
            pos = f.end
        if not counts:
            return Redaction(text)
        out.append(text[pos:])
        return Redaction("".join(out), dict(counts), frozenset(blocked))

    def redact_json(self, value: Any, actions: Mapping[Entity, Action]) -> tuple[Any, Counter[str]]:
        """Redact every string inside a JSON-like value (dict keys are left alone)."""
        counts: Counter[str] = Counter()

        def walk(v: Any) -> Any:
            if isinstance(v, str):
                r = self.redact(v, actions)
                counts.update(r.counts)
                return r.text
            if isinstance(v, dict):
                return {k: walk(x) for k, x in v.items()}
            if isinstance(v, list | tuple):
                return [walk(x) for x in v]
            return v

        return walk(value), counts


ALL_MASK: Mapping[Entity, Action] = {e: "mask" for e in ENTITIES if e != "ROUTING_NUMBER"}


class RedactingFilter(logging.Filter):
    """Logging filter that masks PAN/SSN/account numbers in messages and `extra=` fields.

    Attach it to a handler (not a logger) so it also covers records propagated from
    child loggers. Installed process-wide when FINGUARD_ENABLED=true (D7: logs too).
    """

    _STANDARD = frozenset(vars(logging.makeLogRecord({})).keys()) | {"message", "asctime"}

    def __init__(self, dlp: Dlp, actions: Mapping[Entity, Action] = ALL_MASK) -> None:
        super().__init__("finguard-redaction")
        self._dlp = dlp
        self._actions = actions

    def filter(self, record: logging.LogRecord) -> bool:
        if record.args:
            record.msg = record.getMessage()
            record.args = None
        if isinstance(record.msg, str):
            record.msg = self._dlp.redact(record.msg, self._actions).text
        for key, value in list(vars(record).items()):
            if key in self._STANDARD or key.startswith("_"):
                continue
            if isinstance(value, str):
                setattr(record, key, self._dlp.redact(value, self._actions).text)
            elif isinstance(value, dict | list):
                setattr(record, key, self._dlp.redact_json(value, self._actions)[0])
        return True


def install_log_redaction(handler: logging.Handler, dlp: Dlp) -> None:
    if not any(isinstance(f, RedactingFilter) for f in handler.filters):
        handler.addFilter(RedactingFilter(dlp))


# ------------------------------------------------------------------------- Presidio (opt.)
_PRESIDIO_MAP: dict[str, Entity] = {
    "CREDIT_CARD": "PAN",
    "US_SSN": "SSN",
    "US_BANK_NUMBER": "ACCOUNT_NUMBER",
    "ABA_ROUTING_NUMBER": "ROUTING_NUMBER",
}


class PresidioRecognizer:
    """Adapter that adds Presidio's financial recognizers to the custom ones."""

    def __init__(self, analyzer: Any, score_threshold: float = 0.5) -> None:
        self._analyzer = analyzer
        self._threshold = score_threshold

    def find(self, text: str) -> list[Finding]:
        results = self._analyzer.analyze(
            text=text, entities=list(_PRESIDIO_MAP), language="en", score_threshold=self._threshold
        )
        findings = []
        for r in results:
            digits = re.sub(r"\D", "", text[r.start : r.end])
            findings.append(
                Finding(_PRESIDIO_MAP[r.entity_type], r.start, r.end, digits[-4:], "presidio")
            )
        return findings


def presidio_recognizer(spacy_model: str = "en_core_web_sm") -> PresidioRecognizer | None:
    """A Presidio-backed recognizer, or None (logged) if Presidio or the model is missing."""
    try:
        from presidio_analyzer import AnalyzerEngine  # type: ignore[import-not-found]
        from presidio_analyzer.nlp_engine import (  # type: ignore[import-not-found]
            NlpEngineProvider,
        )

        nlp = NlpEngineProvider(
            nlp_configuration={
                "nlp_engine_name": "spacy",
                "models": [{"lang_code": "en", "model_name": spacy_model}],
            }
        ).create_engine()
        return PresidioRecognizer(AnalyzerEngine(nlp_engine=nlp, supported_languages=["en"]))
    except Exception as exc:  # optional dependency: fall back to the custom recognizers
        log.warning(
            "presidio_unavailable",
            extra={"error": f"{type(exc).__name__}: {exc}", "fallback": "custom recognizers"},
        )
        return None


def build_dlp(presidio_enabled: bool = False, spacy_model: str = "en_core_web_sm") -> Dlp:
    recognizers: list[Recognizer] = [RegexRecognizer()]
    if presidio_enabled and (p := presidio_recognizer(spacy_model)) is not None:
        recognizers.append(p)
    return Dlp(recognizers)
