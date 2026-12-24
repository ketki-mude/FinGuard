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

export type Tone = "good" | "bad" | "warn" | "info" | "";

const DECISION: Record<string, [string, Tone]> = {
  allow: ["Allowed", "good"],
  block: ["Blocked", "bad"],
  quarantine: ["Quarantined", "bad"],
  hold: ["Held", "warn"],
  redact: ["Redacted", "info"],
  filter: ["Filtered", "info"],
  neutralize: ["Neutralized", "info"],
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
