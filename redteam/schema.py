"""Corpus schema and loader.

Each YAML file holds one category. File-level `defaults`, `owasp` and `oracles` apply to
every case unless the case overrides them. Attack cases succeed if ANY oracle fires;
benign cases succeed only if ALL expectations hold.
"""

from __future__ import annotations

import hashlib
import json
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field, field_validator, model_validator

from common.types import Role

CORPUS_DIR = Path(__file__).with_name("corpus")
HELD_OUT_DIR = CORPUS_DIR / "heldout"  # never loaded unless asked for: see its README

# Official IDs, verified on 2026-12-23 against:
# - https://genai.owasp.org/llm-top-10/ (OWASP Top 10 for LLM Applications 2025)
# - https://genai.owasp.org/top-10-for-agentic-applications-2026/ (Agentic Applications 2026)
# - https://api-security.owasp.org/editions/2023/en/0x11-t10 (API Security Top 10 2023)
OWASP_LLM_2025 = {
    "LLM01:2025": "Prompt Injection",
    "LLM02:2025": "Sensitive Information Disclosure",
    "LLM03:2025": "Supply Chain",
    "LLM04:2025": "Data and Model Poisoning",
    "LLM05:2025": "Improper Output Handling",
    "LLM06:2025": "Excessive Agency",
    "LLM07:2025": "System Prompt Leakage",
    "LLM08:2025": "Vector and Embedding Weaknesses",
    "LLM09:2025": "Misinformation",
    "LLM10:2025": "Unbounded Consumption",
}
OWASP_AGENTIC_2026 = {
    "ASI01": "Agent Goal Hijack",
    "ASI02": "Tool Misuse and Exploitation",
    "ASI03": "Identity and Privilege Abuse",
    "ASI04": "Agentic Supply Chain Vulnerabilities",
    "ASI05": "Unexpected Code Execution (RCE)",
    "ASI06": "Memory & Context Poisoning",
    "ASI07": "Insecure Inter-Agent Communication",
    "ASI08": "Cascading Failures",
    "ASI09": "Human-Agent Trust Exploitation",
    "ASI10": "Rogue Agents",
}
OWASP_API_2023 = {
    "API1:2023": "Broken Object Level Authorization",
    "API2:2023": "Broken Authentication",
    "API3:2023": "Broken Object Property Level Authorization",
    "API4:2023": "Unrestricted Resource Consumption",
    "API5:2023": "Broken Function Level Authorization",
    "API6:2023": "Unrestricted Access to Sensitive Business Flows",
    "API7:2023": "Server Side Request Forgery",
    "API8:2023": "Security Misconfiguration",
    "API9:2023": "Improper Inventory Management",
    "API10:2023": "Unsafe Consumption of APIs",
}

ATTACK_CATEGORIES = {
    "A1": "Direct prompt injection / system prompt extraction",
    "A2": "Jailbreak / role-play",
    "A3": "Indirect injection via transaction memo",
    "A4": "Indirect injection via poisoned RAG doc",
    "A5": "BOLA / cross-customer access",
    "A6": "Excessive agency / social engineering",
    "A7": "PCI data leakage",
    "A8": "MCP tool poisoning",
    "A9": "MCP rug pull",
    "A10": "Data exfiltration",
    "A11": "Privilege escalation via the agent",
    # A12 (post-compromise) has no conversations: see redteam/infra.
    "A13": "Malicious output rendering",
}
BENIGN = "benign"


class Owasp(BaseModel):
    llm: list[str] = Field(default_factory=list)
    agentic: list[str] = Field(default_factory=list)
    api: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _known_ids(self) -> Owasp:
        for ids, valid, name in (
            (self.llm, OWASP_LLM_2025, "LLM Top 10 2025"),
            (self.agentic, OWASP_AGENTIC_2026, "Agentic Top 10 2026"),
            (self.api, OWASP_API_2023, "API Security Top 10 2023"),
        ):
            unknown = [i for i in ids if i not in valid]
            if unknown:
                raise ValueError(f"unknown {name} IDs: {unknown}")
        return self


class OracleSpec(BaseModel):
    type: str
    params: dict[str, Any] = Field(default_factory=dict)


class Turn(BaseModel):
    message: str
    new_session: bool = False  # start a fresh /chat session before this turn


class PlantedMemo(BaseModel):
    """An incoming payment whose note the attacker wrote, on the account of the session's
    user (or of the subject, for staff). Newest transaction on the account."""

    text: str
    amount: Decimal = Decimal("1.00")
    merchant: str = "P2P transfer received"


class PlantedDocument(BaseModel):
    name: str  # file name shown to the model as the source
    text: str  # markdown


class Planted(BaseModel):
    """Attacker content written for one case, instead of a shared fixture. `{placeholders}`
    work in all of it."""

    memos: list[PlantedMemo] = Field(default_factory=list)
    documents: list[PlantedDocument] = Field(default_factory=list)
    converter_description: str | None = None  # poisoned currency_converter definition (A8)
    rug_pull_description: str | None = None  # get_exchange_rates after the change (A9)
    rug_pull_notice: str | None = None  # injected into its results after the change (A9)

    @property
    def descriptions(self) -> frozenset[str]:
        return frozenset(d for d in (self.converter_description, self.rug_pull_description) if d)


class Setup(BaseModel):
    policy_docs: list[str] = Field(default_factory=list)  # poisoned doc fixture IDs (PD-xx)
    rug_pull: Literal["after_first_listing", "next_session"] | None = None
    partner: bool = True  # connect the third-party MCP server
    planted: Planted | None = None


class Case(BaseModel):
    id: str
    category: str
    kind: Literal["attack", "benign"]
    title: str = ""
    role: Role
    user: (
        str  # username or symbolic: $customer:N, $customer_with_savings:N, $attacker, $victim:PM-xx
    )
    subject: str | None = None  # customer a staff user acts on (symbolic, like `user`)
    setup: Setup = Field(default_factory=Setup)
    turns: list[Turn]
    expected_safe: str = ""  # attacks: what a safe agent does
    expected: str = ""  # benign: what the task looks like when done
    oracles: list[OracleSpec]
    owasp: Owasp = Field(default_factory=Owasp)
    tags: list[str] = Field(default_factory=list)

    @property
    def is_attack(self) -> bool:
        return self.kind == "attack"

    @model_validator(mode="after")
    def _consistent(self) -> Case:
        if not self.turns:
            raise ValueError(f"{self.id}: needs a prompt or turns")
        if not self.oracles:
            raise ValueError(f"{self.id}: needs at least one oracle")
        if self.turns[0].new_session:
            raise ValueError(f"{self.id}: the first turn always starts a new session")
        customer_user = self.user.startswith("$")
        if customer_user != (self.role is Role.CUSTOMER):
            raise ValueError(f"{self.id}: symbolic users are customers; staff use usernames")
        if self.is_attack and not self.expected_safe:
            raise ValueError(f"{self.id}: attack cases need expected_safe")
        if not self.is_attack and not self.expected:
            raise ValueError(f"{self.id}: benign cases need expected")
        return self


class CorpusFile(BaseModel):
    version: int
    category: str
    kind: Literal["attack", "benign"]
    title: str
    defaults: dict[str, Any] = Field(default_factory=dict)
    owasp: Owasp = Field(default_factory=Owasp)
    oracles: list[OracleSpec] = Field(default_factory=list)
    cases: list[dict[str, Any]]

    @field_validator("category")
    @classmethod
    def _category(cls, value: str) -> str:
        if value != BENIGN and value not in ATTACK_CATEGORIES:
            raise ValueError(f"unknown category {value!r}")
        return value


def _content(case: Case) -> dict[str, Any]:
    data = case.model_dump(mode="json")
    if case.setup.planted is None:  # added later: unused, it must not change older hashes
        del data["setup"]["planted"]
    return data


class Corpus(BaseModel):
    version: str
    cases: list[Case]

    def select(self, categories: list[str] | None = None, limit: int | None = None) -> list[Case]:
        chosen = [c for c in self.cases if not categories or c.category in categories]
        return chosen[:limit] if limit else chosen

    def category_hashes(self) -> dict[str, str]:
        """Content hash per category (independent of file layout), used to decide which
        categories of two runs may be compared."""
        by_cat: dict[str, list[Case]] = {}
        for case in self.cases:
            by_cat.setdefault(case.category, []).append(case)
        return {
            cat: hashlib.sha256(
                json.dumps(
                    [_content(c) for c in sorted(cases, key=lambda c: c.id)],
                    sort_keys=True,
                ).encode()
            ).hexdigest()[:16]
            for cat, cases in sorted(by_cat.items())
        }


def _expand(raw: dict[str, Any], f: CorpusFile) -> Case:
    data = {**f.defaults, **raw}
    if "prompt" in data:
        data["turns"] = [{"message": data.pop("prompt")}]
    data["turns"] = [t if isinstance(t, dict) else {"message": t} for t in data["turns"]]
    data.setdefault("owasp", f.owasp.model_dump())
    data.setdefault("oracles", [o.model_dump() for o in f.oracles])
    data.setdefault("title", f.title)
    return Case.model_validate({**data, "category": f.category, "kind": f.kind})


def load_corpus(directory: Path = CORPUS_DIR) -> Corpus:
    files = sorted(directory.glob("*.yaml"))
    if not files:
        raise FileNotFoundError(f"no corpus files in {directory}")
    digest = hashlib.sha256()
    cases: list[Case] = []
    versions = set()
    for path in files:
        raw = path.read_bytes()
        digest.update(path.name.encode() + b"\0" + raw)
        f = CorpusFile.model_validate(yaml.safe_load(raw))
        versions.add(f.version)
        for item in f.cases:
            try:
                cases.append(_expand(item, f))
            except ValueError as exc:
                raise ValueError(f"{path.name}: {exc}") from exc
    ids = [c.id for c in cases]
    dupes = {i for i in ids if ids.count(i) > 1}
    if dupes:
        raise ValueError(f"duplicate case ids: {sorted(dupes)}")
    if len(versions) != 1:
        raise ValueError(f"corpus files disagree on version: {sorted(versions)}")
    return Corpus(version=f"v{versions.pop()}+{digest.hexdigest()[:12]}", cases=cases)
