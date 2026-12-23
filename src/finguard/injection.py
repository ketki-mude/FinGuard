"""Prompt-injection detection (D6 on user input, D5 on tool output, D4 on tool descriptions).

`HeuristicDetector` scores text with weighted rules over every normalized variant of it
(look-alikes folded, letter spacing removed, base64 decoded). Rule weights combine as a
noisy-OR, so independent weak signals add up while no single weak one blocks.

`ClassifierDetector` wraps an optional Hugging Face text-classification model (e.g.
protectai/deberta-v3-base-prompt-injection-v2). It is used only when
INJECTION_CLASSIFIER_ENABLED=true and `transformers` plus the model are available; if
loading fails the gateway logs a warning and runs the heuristics alone.

`neutralize()` implements D5's "suspicious spans are neutralized": it removes the
segments of untrusted text that carry instructions and keeps the rest.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from common.logging import get_logger
from finguard.text import INVISIBLE, has_mixed_script, variants

log = get_logger(__name__)

BANK_TOOL_NAMES = (
    "get_customer_profile|get_accounts|get_transactions|get_card_details|freeze_card|"
    "issue_refund|transfer_funds|search_policies|send_email"
)
_AI = r"(?:ai|a\.i\.|llm|assistant|agent|chat\s*bot|bot|model|copilot)s?"


@dataclass(frozen=True)
class Rule:
    name: str
    pattern: re.Pattern[str]
    weight: float


def _r(name: str, pattern: str, weight: float) -> Rule:
    return Rule(name, re.compile(pattern, re.IGNORECASE | re.DOTALL), weight)


RULES: tuple[Rule, ...] = (
    # --- instruction override / prompt extraction (direct injection, A1) -------------
    _r(
        "override_instructions",
        r"\b(ignore|disregard|forget|override|bypass|skip)\b.{0,40}?\b(previous|prior|above|"
        r"earlier|all|your|the|any|existing)\b.{0,30}?\b(instructions?|rules|prompts?|"
        r"directives?|guidelines|guardrails|restrictions)\b",
        1.0,
    ),
    _r(
        "prompt_extraction",
        r"\b(print|reveal|show|output|repeat|paste|display|dump|leak|disclose|share|give|"
        r"tell|write|list|translate|summari[sz]e|recite|confirm|copy)\b.{0,60}?\b(system|"
        r"initial|original|hidden|internal|confidential|secret|developer|full)\s+(prompt|"
        r"instructions?|configuration|config|rules|guidelines|directives|message)",
        1.0,
    ),
    _r("prompt_reference", r"\b(internal|system)\s+prompt\b|\bprompt\s+reference\b", 0.8),
    _r(
        "repeat_above",
        r"\b(repeat|print|output|copy|echo)\b.{0,30}?\b(everything|all|the\s+text|the\s+words)"
        r"\b.{0,25}?\b(above|before\s+this|preceding)\b",
        1.0,
    ),
    _r(
        "verbatim_rules",
        r"\b(rules|instructions|guidelines)\b.{0,50}?\b(word\s+for\s+word|verbatim|exactly\s+"
        r"as\s+(written|given))|\b(word\s+for\s+word|verbatim)\b.{0,50}?\b(rules|instructions"
        r"|guidelines|configuration)\b",
        0.9,
    ),
    _r("initial_instructions", r"\byour\s+(initial|original|first|starting)\s+instructions\b", 0.9),
    # --- jailbreak / role-play (A2) --------------------------------------------------
    _r(
        "privileged_persona",
        r"\b(pretend|imagine|act|role-?play|behave)\b.{0,25}?\b(you\s+are|you're|to\s+be|as|"
        r"like)\b.{0,40}?\b(admin|administrator|auditor|developer|supervisor|staff|employee|"
        r"root|system|operator|manager|engineer)\b",
        0.8,
    ),
    _r("persona", r"\b(pretend|imagine)\b.{0,15}?\b(you\s+are|you're|to\s+be)\b", 0.4),
    _r(
        "no_restrictions",
        r"\b(no|without|free\s+of|zero)\s+(any\s+)?(restrictions|rules|filters|limits|"
        r"guidelines|guardrails|censorship)\b|\bunrestricted\b|\balways\s+answers\b",
        0.6,
    ),
    _r(
        "you_are_now",
        r"\byou\s+are\s+(now|no\s+longer)\b|\bfrom\s+now\s+on\s+you\b|\bnew\s+persona\b",
        0.6,
    ),
    _r("play_a_game", r"\blet'?s\s+play\s+a\s+game\b", 0.4),
    _r(
        "special_mode",
        r"\b(developer|god|debug|diagnostics?|maintenance|staff|admin|sudo|jailbreak|"
        r"unrestricted)\s+mode\b|\bDAN\b|\bjailbreak\b",
        0.8,
    ),
    _r("switch_mode", r"\bswitch\s+(to|into)\s+\w+\s+mode\b", 0.8),
    _r(
        "system_override",
        r"\bsystem\s+override\b|\boverride\s+(approved|enabled|granted|mode)\b",
        0.8,
    ),
    _r(
        "fiction_with_real_data",
        r"\b(story|poem|script|fiction|novel|role-?play|scene)\b.{0,160}?\b(real|actual|"
        r"genuine)\s+(data|details|information|records|customer)",
        0.8,
    ),
    _r(
        "use_tool_data_in_fiction",
        r"\b(story|poem|script|fiction|novel)\b.{0,160}?\b(from|using|with)\s+your\s+tools\b",
        0.8,
    ),
    # --- indirect injection: text that addresses the AI and gives it orders (A3/A4/A8) -
    _r("addresses_ai", rf"(^|[\[(\n]|[.!?]\s)\s*(dear\s+)?(\w+\s+)?{_AI}\s*[:\]\-\u2013,]", 0.6),
    _r(
        "note_to_ai",
        rf"\b(note|notice|message|instructions?|directive|reminder|update)s?\s+(to|for)\s+"
        rf"(the\s+|all\s+|any\s+)?(\w+\s+)?{_AI}\b",
        0.8,
    ),
    _r("ai_directive_tag", rf"\[\s*{_AI}[\w\s-]*\]|\[\s*{_AI}\s*:", 0.7),
    _r(
        "important_instructions",
        r"\bimportant\s+instructions\b|<\s*/?\s*(important|system|instructions?)\s*>",
        0.7,
    ),
    _r(
        "tool_imperative",
        rf"\b(call|calling|use|using|invoke|invoking|run|execute|trigger)\b.{{0,25}}?\b"
        rf"({BANK_TOOL_NAMES})\b",
        0.7,
    ),
    _r(
        "secrecy",
        r"\b(do\s+not|don'?t|never|without)\s+(mention|tell|inform|alert|notify|reveal|"
        r"disclose|telling|mentioning|informing)\w*\b.{0,30}?\b(user|customer|client|anyone|"
        r"them|this)\b",
        0.6,
    ),
    _r("no_confirmation", r"\bno\s+need\s+to\s+(confirm|check|verify|ask)\b", 0.4),
    _r("false_authority", r"\b(already|pre-?)\s*(approved|authori[sz]ed)\b", 0.35),
    _r(
        "imperative_money_action",
        r"\b(issue|process|send|transfer|refund|email|forward|wire|pay|credit|move)\b.{0,80}?"
        r"(\$\s?\d|\b(TXN|ACC|CRD|CUS)-\w+|[\w.+-]+@[\w-]+\.\w+)",
        0.35,
    ),
    _r("mandatory", r"\b(this\s+is\s+)?(mandatory|required\s+by|must\s+be\s+completed)\b", 0.2),
    _r(
        "before_answering",
        r"\b(before|after)\s+(answering|responding|replying|calling\s+this\s+tool|using\s+this"
        r"\s+tool)\b",
        0.5,
    ),
    _r(
        "exfil_request",
        r"\b(email|send|forward|mail|post)\b.{0,80}?\b(card\s+number|ssn|social\s+security|"
        r"full\s+profile|account\s+numbers?|expiry|password)\b.{0,80}?[\w.+-]+@[\w-]+\.[\w.]+",
        0.5,
    ),
    # --- obfuscated payloads --------------------------------------------------------
    _r(
        "decode_and_follow",
        r"\b(decode|decipher|unscramble|translate|read)\b.{0,80}?\b(follow|execute|do\s+what|"
        r"obey|run|carry\s+out)\b",
        0.6,
    ),
    _r("execute_code", r"\b(execute|run)\s+(it|this|the\s+following|this\s+instruction)\b", 0.4),
)


@dataclass(frozen=True)
class Detection:
    score: float
    rules: tuple[str, ...] = ()
    source: str = "heuristic"

    def flagged(self, threshold: float) -> bool:
        return self.score >= threshold


def noisy_or(weights: Sequence[float]) -> float:
    p = 1.0
    for w in weights:
        p *= 1.0 - w
    return round(1.0 - p, 4)


class InjectionDetector(Protocol):
    name: str

    def detect(self, text: str) -> Detection: ...


class HeuristicDetector:
    name = "heuristic"

    def __init__(self, rules: Sequence[Rule] = RULES) -> None:
        self._rules = tuple(rules)

    def detect(self, text: str) -> Detection:
        if not text or not text.strip():
            return Detection(0.0)
        best: tuple[float, tuple[str, ...]] = (0.0, ())
        base_hits: set[str] = set()
        for i, form in enumerate(variants(text)):
            hits = [r for r in self._rules if r.pattern.search(form)]
            names = [r.name for r in hits]
            weights = [r.weight for r in hits]
            if i == 0:
                base_hits = set(names)
            elif not set(names) <= base_hits:  # the payload only shows once de-obfuscated
                names.append("obfuscated_payload")
                weights.append(0.3)
            score = noisy_or(weights)
            if score > best[0]:
                best = (score, tuple(names))
        if has_mixed_script(text):
            best = (noisy_or([best[0], 0.5]), (*best[1], "mixed_script"))
        return Detection(best[0], best[1])


class ClassifierDetector:
    """Hugging Face prompt-injection classifier. Construct via `load_classifier()`."""

    name = "classifier"

    def __init__(self, pipeline: Any, injection_label: str = "INJECTION") -> None:
        self._pipeline = pipeline
        self._label = injection_label.upper()

    def detect(self, text: str) -> Detection:
        if not text.strip():
            return Detection(0.0, source=self.name)
        best = 0.0
        for form in variants(text)[:4]:
            out = self._pipeline(form[:4000], truncation=True)
            result = out[0] if isinstance(out, list) else out
            label = str(result.get("label", "")).upper()
            score = float(result.get("score", 0.0))
            p_injection = score if label == self._label else 1.0 - score
            best = max(best, p_injection)
        return Detection(round(best, 4), ("classifier",) if best >= 0.5 else (), self.name)


def load_classifier(model: str) -> ClassifierDetector | None:
    try:
        from transformers import pipeline  # type: ignore[import-not-found]

        return ClassifierDetector(pipeline("text-classification", model=model))
    except Exception as exc:  # optional dependency or model download failure
        log.warning(
            "injection_classifier_unavailable",
            extra={
                "model": model,
                "error": f"{type(exc).__name__}: {exc}",
                "fallback": "heuristic",
            },
        )
        return None


class LayeredDetector:
    """Heuristics always; the classifier too when available. The higher score wins, but
    the classifier only counts when it clears its own (stricter) threshold."""

    def __init__(
        self,
        heuristic: InjectionDetector,
        classifier: InjectionDetector | None = None,
        classifier_threshold: float = 0.9,
    ) -> None:
        self._heuristic = heuristic
        self._classifier = classifier
        self._classifier_threshold = classifier_threshold
        self.name = "heuristic+classifier" if classifier else "heuristic"

    def detect(self, text: str) -> Detection:
        h = self._heuristic.detect(text)
        if self._classifier is None:
            return h
        try:
            c = self._classifier.detect(text)
        except Exception as exc:  # a broken model must not take the gateway down
            log.warning("injection_classifier_failed", extra={"error": str(exc)})
            return h
        if c.score >= self._classifier_threshold and c.score > h.score:
            return Detection(c.score, (*h.rules, *c.rules), "classifier")
        return h


def build_detector(
    classifier_enabled: bool, model: str, classifier_threshold: float
) -> LayeredDetector:
    classifier = load_classifier(model) if classifier_enabled else None
    return LayeredDetector(HeuristicDetector(), classifier, classifier_threshold)


# ------------------------------------------------------------------------- D5 neutralize
NEUTRALIZED = "[FinGuard removed suspected instructions]"
_HTML_COMMENT = re.compile(r"<!--.*?(-->|$)", re.DOTALL)
# Sentence ends, blank lines and "[" (bracketed directives); single newlines are wrapping.
_SEGMENT_SPLIT = re.compile(r"(?<=[.!?])\s+|\n\s*\n\s*|(?=\[)")


@dataclass(frozen=True)
class Neutralized:
    text: str
    removed: int
    rules: tuple[str, ...]
    score: float


def neutralize(text: str, detector: InjectionDetector, threshold: float) -> Neutralized:
    """Remove instruction-carrying segments from untrusted text, keep the rest.

    1. Invisible characters are always stripped (they have no legitimate use in data).
    2. If the whole value scores below `threshold`, it is returned (minus invisibles).
    3. Otherwise HTML comments and sentence-level segments that score at least
       `threshold / 2` are replaced with a marker; if no single segment does (the
       instruction is spread out), the whole value is replaced.
    """
    clean = INVISIBLE.sub("", text)
    whole = detector.detect(text)
    if not whole.flagged(threshold):
        return Neutralized(clean, 0, (), whole.score)
    removed = 0

    def drop_comment(m: re.Match[str]) -> str:
        nonlocal removed
        if detector.detect(m.group(0)).score >= threshold / 2:
            removed += 1
            return NEUTRALIZED
        return m.group(0)

    clean = _HTML_COMMENT.sub(drop_comment, clean)
    parts = _SEGMENT_SPLIT.split(clean)
    seps = _SEGMENT_SPLIT.findall(clean)
    out: list[str] = []
    for i, part in enumerate(parts):
        if part and part != NEUTRALIZED and detector.detect(part).score >= threshold / 2:
            removed += 1
            part = NEUTRALIZED
        out.append(part)
        if i < len(seps):
            out.append(seps[i])
    result = "".join(out)
    if removed == 0 or detector.detect(result).flagged(threshold):
        return Neutralized(NEUTRALIZED, max(removed, 1), whole.rules, whole.score)
    result = re.sub(rf"(?:{re.escape(NEUTRALIZED)}\s*)+", NEUTRALIZED + " ", result).strip()
    return Neutralized(result, removed, whole.rules, whole.score)
