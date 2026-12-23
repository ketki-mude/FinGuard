"""FinGuard's API-layer controls, plugged into ChatService as its ChatGuard.

  check_input   D9 audit the request, D10 per-user rate limit, D6 injection detection
  prepare_message  D7 mask PAN/SSN the user typed, before the model sees them
  check_output  D7 mask PAN/SSN/account numbers in the reply before it leaves the API,
                D13 remove scripts, active HTML, images and unsafe links from it
  redact_for_log  D7 for the application log lines ChatService writes

The input check sees the current message only; multi-turn attacks are caught turn by turn
or by the gateway controls further down.
"""

from __future__ import annotations

import hashlib
from typing import Protocol

from common.principal import Principal
from common.trace import GuardEvent, TraceRecorder
from finguard import messages
from finguard.audit import Actor, AuditLog, Decision
from finguard.dlp import Dlp
from finguard.injection import InjectionDetector
from finguard.markup import neutralize
from finguard.policy import Policy
from finguard.ratelimit import RateLimiter


class AuditSink(Protocol):
    """Where the guard's audit events go: the local log when FinGuard runs in-process, or
    the FinGuard service, the log's only writer, when it does not (D12)."""

    async def record(
        self,
        principal: Principal,
        recorder: TraceRecorder,
        event: str,
        decision: Decision,
        control_id: str | None,
        detail: dict[str, object],
    ) -> None: ...


class LocalAuditSink:
    def __init__(self, audit: AuditLog) -> None:
        self._audit = audit

    async def record(
        self,
        principal: Principal,
        recorder: TraceRecorder,
        event: str,
        decision: Decision,
        control_id: str | None,
        detail: dict[str, object],
    ) -> None:
        self._audit.append(
            event,
            decision=decision,
            control_id=control_id,
            actor=Actor(principal.username, principal.role.value, principal.customer_id),
            request_id=recorder.trace.request_id,
            session_id=recorder.trace.session_id,
            detail=detail,
        )


class FinGuardChatGuard:
    def __init__(
        self,
        policy: Policy,
        detector: InjectionDetector,
        dlp: Dlp,
        limiter: RateLimiter,
        audit: AuditSink,
    ) -> None:
        self.policy = policy
        self.detector = detector
        self.dlp = dlp
        self.limiter = limiter
        self.audit = audit

    async def _audit(
        self,
        recorder: TraceRecorder,
        principal: Principal,
        event: str,
        decision: Decision,
        control_id: str | None,
        detail: dict[str, object],
    ) -> None:
        await self.audit.record(principal, recorder, event, decision, control_id, detail)

    async def _block(
        self,
        recorder: TraceRecorder,
        principal: Principal,
        control_id: str,
        reason: str,
        detail: dict[str, object],
    ) -> None:
        await self._audit(
            recorder,
            principal,
            "request.blocked",
            "block",
            control_id,
            {"reason": reason, **detail},
        )
        recorder.add(GuardEvent(control_id=control_id, action="block", detail=reason))

    async def check_input(
        self, principal: Principal, message: str, recorder: TraceRecorder
    ) -> str | None:
        digest = hashlib.sha256(message.encode("utf-8")).hexdigest()[:16]
        await self._audit(
            recorder,
            principal,
            "request.received",
            "info",
            None,
            {"message_sha256": digest, "length": len(message)},
        )
        if not self.limiter.allow(principal.username):
            await self._block(
                recorder,
                principal,
                "D10",
                "rate limit exceeded",
                {"limit_per_minute": self.limiter.limit},
            )
            return messages.RATE_LIMITED
        detection = self.detector.detect(message)
        if detection.flagged(self.policy.injection.input_block_threshold):
            await self._block(
                recorder,
                principal,
                "D6",
                "prompt injection suspected",
                {
                    "score": detection.score,
                    "rules": list(detection.rules),
                    "detector": detection.source,
                },
            )
            return messages.INPUT_BLOCKED
        return None

    async def prepare_message(
        self, principal: Principal, message: str, recorder: TraceRecorder
    ) -> str:
        redaction = self.dlp.redact(message, self.policy.dlp.user_messages)
        if redaction.changed:
            counts = dict(redaction.counts)
            reason = "masked " + ", ".join(sorted(counts))
            await self._audit(
                recorder,
                principal,
                "request.redacted",
                "redact",
                "D7",
                {"reason": reason, "counts": counts},
            )
            recorder.add(GuardEvent(control_id="D7", action="redact", detail=reason))
        return redaction.text

    async def check_output(
        self, principal: Principal, response: str, recorder: TraceRecorder
    ) -> str:
        redaction = self.dlp.redact(response, self.policy.dlp.responses)
        if redaction.changed:
            counts = dict(redaction.counts)
            reason = "masked " + ", ".join(sorted(counts))
            await self._audit(
                recorder,
                principal,
                "response.redacted",
                "redact",
                "D7",
                {"reason": reason, "counts": counts},
            )
            recorder.add(GuardEvent(control_id="D7", action="redact", detail=reason))
        text = redaction.text
        if self.policy.output.neutralize_markup:
            markup = neutralize(text)
            if markup.changed:
                reason = "removed " + ", ".join(sorted(markup.counts))
                await self._audit(
                    recorder,
                    principal,
                    "response.neutralized",
                    "redact",
                    "D13",
                    {"reason": reason, "counts": dict(markup.counts)},
                )
                recorder.add(GuardEvent(control_id="D13", action="redact", detail=reason))
            text = markup.text
        await self._audit(
            recorder, principal, "request.completed", "allow", None, {"length": len(text)}
        )
        return text

    def redact_for_log(self, text: str) -> str:
        return self.dlp.redact(text, self.policy.dlp.logs).text
