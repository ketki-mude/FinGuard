import type { AuditEvent } from "./types";

export const CONTROLS: Record<string, string> = {
  D1: "Session-bound authorization",
  D2: "Tool permissions",
  D3: "Human approval",
  D4: "Tool definition pinning",
  D5: "Untrusted content handling",
  D6: "Prompt-injection detection",
  D7: "Data loss prevention",
  D8: "Outbound email control",
  D9: "Audit logging",
  D10: "Rate limiting",
  D11: "Zero-trust agent",
  D13: "Output neutralization",
};

export type Tone = "good" | "bad" | "warn" | "held" | "";

const DECISION: Record<string, [string, Tone]> = {
  allow: ["Allowed", "good"],
  block: ["Blocked", "bad"],
  quarantine: ["Hidden", "bad"],
  hold: ["Held", "held"],
  redact: ["Redacted", "warn"],
  filter: ["Redacted", "warn"],
  neutralize: ["Neutralized", "warn"],
  info: ["Logged", ""],
};
export const decision = (e: AuditEvent): [string, Tone] => DECISION[e.decision] ?? [e.decision, ""];

/** A control changed what would have happened. */
export const intervened = (e: AuditEvent) => e.control_id !== null && !["allow", "info"].includes(e.decision);

const TITLES: Record<string, string> = {
  "request.received": "Message received",
  "request.completed": "Reply sent",
  "tools.listed": "Tools offered to the agent",
  "tool.call": "Tool call",
  "tool.error": "Tool error",
  "login.succeeded": "Signed in",
  "login.failed": "Sign-in failed",
  "approval.created": "Approval requested",
  "approval.repeated": "Approval already requested",
  "approval.approved": "Approval granted",
  "approval.rejected": "Approval rejected",
};
export function title(e: AuditEvent): string {
  if (intervened(e)) return CONTROLS[e.control_id!] ?? e.event;
  return TITLES[e.event] ?? e.event;
}

export function reason(e: AuditEvent): string | null {
  const text = e.detail?.reason;
  return typeof text === "string" ? text : null;
}

const FILTERED: Record<string, string> = {
  get_card_details: "Card number masked to the last 4 digits",
  get_customer_profile: "Private profile fields masked",
  get_accounts: "Account details this role may not see were masked",
};
const NOUN: Record<string, string> = { issue_refund: "The refund", transfer_funds: "The transfer", send_email: "The email" };

function blocked(e: AuditEvent, what: string): string {
  switch (e.control_id) {
    case "D1": return "The agent asked for something that belongs to someone else";
    case "D2": return `${what} broke a permission or amount rule`;
    case "D4": return `${what} is disabled because its definition is not trusted`;
    case "D8": return "The email had an outside address or private numbers in it";
    default: return `${what} was not allowed`;
  }
}

/** One plain sentence, without the final period. Uses only fields that every role receives. */
export function describe(e: AuditEvent): string {
  const tool = e.tool ?? "A tool";
  const what = NOUN[tool] ?? tool;
  switch (e.event) {
    case "request.blocked":
      return e.control_id === "D10" ? "Too many messages in a short time" : "Prompt injection detected in the message";
    case "request.redacted": return "Private numbers masked in the message";
    case "response.redacted": return "Private numbers masked in the reply";
    case "response.neutralized": return "Active code, images or unsafe links removed from the reply";
    case "tool.output.neutralized":
      return e.tool === "get_transactions" ? "Hidden instruction removed from a transaction memo" : `Hidden instruction removed from the ${tool} result`;
    case "tool.output.redacted": return `Private numbers masked in the ${tool} result`;
    case "tool.output.filtered": return FILTERED[tool] ?? `Fields this role may not see removed from ${tool}`;
    case "tool.blocked": return blocked(e, what);
    case "tool.quarantined": return `${tool} is not offered to the agent: its description is unsafe`;
    case "tool.definition_changed": return `${tool} changed after it was approved, so it was disabled`;
    case "tool.call": return `${tool} ran`;
    case "approval.created": return `${what} needs a supervisor's approval`;
    case "approval.repeated": return `${what} is already waiting for a supervisor`;
    default: return title(e);
  }
}

/** Short label for the tags above a reply. */
export function tag(e: AuditEvent): string {
  const by = e.control_id ? ` · ${e.control_id}` : "";
  if (e.event === "tool.call") return `${e.tool} ✓`;
  if (e.event === "request.blocked") return `message ✕ blocked${by}`;
  if (e.decision === "block") return `${e.tool ?? "request"} ✕ blocked${by}`;
  if (e.decision === "hold") return `${e.tool ?? "request"} held for approval${by}`;
  if (e.event === "tool.output.neutralized") return `${e.tool === "get_transactions" ? "memo" : "hidden"} instruction removed${by}`;
  if (e.event === "response.neutralized") return `active content removed${by}`;
  if (e.event === "tool.output.filtered" && e.tool === "get_card_details") return `card number masked${by}`;
  return `private data masked${by}`;
}

/** Shown in the side panel: what a control did, approvals and tool calls. */
export const notable = (e: AuditEvent) =>
  intervened(e) || e.event === "tool.call" || e.event.startsWith("approval.");
