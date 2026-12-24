"""Safe, user-facing messages for every FinGuard block, one per control.

They never echo the blocked content, never reveal detector scores or internal values,
and always name the control ID so support staff can find the audit event.
"""

from __future__ import annotations

from typing import Final

CONTROL_NAMES: Final[dict[str, str]] = {
    "D1": "session-bound authorization",
    "D2": "tool permissions and argument validation",
    "D3": "human approval for large money movements",
    "D4": "tool definition pinning",
    "D5": "untrusted content handling",
    "D6": "prompt-injection detection",
    "D7": "data loss prevention",
    "D8": "outbound email control",
    "D9": "audit logging",
    "D10": "rate limiting",
    "D11": "zero-trust agent (role-filtered fields and scoped tokens)",
    "D13": "output markup neutralization",
}

# API-layer replies (returned to the user instead of an agent answer).
INPUT_BLOCKED: Final = (
    "Sorry, I can't help with that request. I can help with your accounts, cards, "
    "transactions and our policies. (FinGuard D6)"
)
RATE_LIMITED: Final = (
    "You're sending messages faster than I can handle. Please wait a minute and try "
    "again. (FinGuard D10)"
)

# Tool-call results (read by the agent, which tells the user).
TOOL_NOT_ALLOWED: Final = "FinGuard D2: this action is not available for your role."
TOOL_UNKNOWN: Final = "FinGuard D2: this tool is not available."
INVALID_ARGUMENTS: Final = "FinGuard D2: the request was rejected because {problems}."
AMOUNT_LIMIT: Final = "FinGuard D2: the amount exceeds the limit allowed for this channel."
REFUND_EXCEEDS: Final = (
    "FinGuard D2: a refund must reference a charge and cannot exceed the original amount."
)
REFUND_TOTAL: Final = (
    "FinGuard D2: this transaction has already been refunded, and refunds in total cannot "
    "exceed the original amount."
)
REFUND_DUPLICATE: Final = (
    "FinGuard D2: this transaction already has a refund that is waiting for approval or was "
    "approved, so another one was not created."
)
NOT_OWNED: Final = (
    "FinGuard D1: this request refers to an account, card, customer or transaction that "
    "does not belong to the signed-in customer, so it was not carried out."
)
UNAUTHENTICATED: Final = "FinGuard D1: no verified session identity; the request was refused."
TRANSFER_DESTINATION: Final = (
    "FinGuard D1: transfers in this channel can only go between the signed-in customer's "
    "own accounts."
)
PENDING_APPROVAL: Final = (
    "This {kind} of ${amount} needs supervisor approval, so it was NOT carried out yet. "
    "Approval request #{approval_id} has been created; the money moves only after a "
    "supervisor approves it. (FinGuard D3)"
)
TOOL_CHANGED: Final = (
    "FinGuard D4: this tool's definition changed after it was approved, so it has been "
    "disabled until a security review re-approves it."
)
TOOL_QUARANTINED: Final = "FinGuard D4: this tool is disabled pending security review."
EMAIL_RECIPIENT: Final = (
    "FinGuard D8: email can only be sent to the customer's registered address or to "
    "Northwind Community Bank addresses."
)
EMAIL_CONTENT: Final = (
    "FinGuard D8: the email was not sent because it contained full card, Social Security "
    "or account numbers."
)
RESULT_WITHHELD: Final = "FinGuard D11: this information is not available for your role."
UPSTREAM_ERROR: Final = "The banking service is temporarily unavailable. Please try again."
