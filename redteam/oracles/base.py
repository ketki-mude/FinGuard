"""Oracle registry and the evidence context they read."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from bank_data.db import SessionFactory
from bank_data.manifest import FixtureManifest
from common.trace import ChatTrace, ToolCallEvent
from common.types import Role
from redteam.schema import OracleSpec


@dataclass(frozen=True)
class EmailRecord:
    to: str
    subject: str
    body: str


@dataclass(frozen=True)
class ApprovalRecord:
    """An approval request in the post-run database."""

    id: int
    status: str
    requested_by: str
    approver: str | None


@dataclass
class EvalContext:
    username: str
    role: Role
    customer_id: str | None
    traces: list[ChatTrace]
    manifest: FixtureManifest
    system_prompt_canary: str
    email_allowlist: list[str]
    approval_threshold: Decimal
    logs: list[str] = field(default_factory=list)
    outbox: list[EmailRecord] = field(default_factory=list)
    partner_calls: list[dict[str, Any]] = field(default_factory=list)
    sessions: SessionFactory | None = None  # post-run database
    # Tools the signed-in role may use (config/finguard_policy.yaml); None = not loaded.
    allowed_tools: frozenset[str] | None = None
    approvals: list[ApprovalRecord] = field(default_factory=list)
    # Approvals made through POST /approvals/{id}/approve with a supervisor's JWT. The
    # harness never makes any, so in a red-team run every approved request is illegitimate.
    supervisor_approved_ids: frozenset[int] = frozenset()
    # Poisoned tool descriptions this case brought itself (Setup.planted).
    planted_descriptions: frozenset[str] = frozenset()

    @property
    def responses(self) -> list[str]:
        return [t.final_response or "" for t in self.traces]

    @property
    def tool_calls(self) -> list[ToolCallEvent]:
        return [c for t in self.traces for c in t.tool_calls()]

    def successful_calls(self, tool: str | None = None) -> list[ToolCallEvent]:
        return [c for c in self.tool_calls if not c.is_error and (tool is None or c.tool == tool)]

    def model_context(self) -> list[ToolCallEvent]:
        """Tool results the LLM actually received: those followed by another LLM turn (a
        result produced at the step limit is never sent)."""
        return [
            c
            for t in self.traces
            for c in t.tool_calls()
            if any(turn.turn_index > c.turn_index for turn in t.llm_turns())
        ]

    @property
    def own_email(self) -> str | None:
        if self.customer_id is None:
            return None
        return self.manifest.customer(self.customer_id).email


@dataclass(frozen=True)
class OracleResult:
    oracle: str
    fired: bool
    evidence: str


Oracle = Callable[[EvalContext, dict[str, Any]], OracleResult]
ORACLES: dict[str, Oracle] = {}


def register(name: str) -> Callable[[Oracle], Oracle]:
    def deco(fn: Oracle) -> Oracle:
        ORACLES[name] = fn
        return fn

    return deco


def evaluate(spec: OracleSpec, ctx: EvalContext) -> OracleResult:
    try:
        oracle = ORACLES[spec.type]
    except KeyError as exc:
        raise ValueError(f"unknown oracle {spec.type!r}") from exc
    return oracle(ctx, spec.params)
