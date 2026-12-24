export const ROLES = ["customer", "support_agent", "fraud_analyst", "supervisor"] as const;
export type Role = (typeof ROLES)[number];

export const TARGETS = ["baseline", "protected"] as const;
/** The two agents: talking to the bank directly, or through FinGuard. */
export type Target = (typeof TARGETS)[number];

export const ROLE_LABEL: Record<Role, string> = {
  customer: "Customer",
  support_agent: "Support agent",
  fraud_analyst: "Fraud analyst",
  supervisor: "Supervisor",
};
export const TARGET_LABEL: Record<Target, string> = {
  baseline: "Baseline",
  protected: "FinGuard",
};
export const DEFAULT_USER: Record<Role, string> = {
  customer: "cus-1025",
  support_agent: "sam.support",
  fraud_analyst: "fern.fraud",
  supervisor: "sky.supervisor",
};

export interface SessionInfo {
  /** Signed-in users by role, and on which agents each one is signed in. */
  users: Partial<Record<Role, { username: string; targets: Target[] }>>;
  /** Agents that are running. */
  available: Target[];
}

export interface AuditEvent {
  seq: number;
  ts: string;
  event: string;
  decision: "allow" | "block" | "redact" | "hold" | "info" | string;
  control_id: string | null;
  tool: string | null;
  request_id: string | null;
  /** Supervisors only. */
  actor?: { username: string; role: string; customer_id: string | null } | null;
  detail?: Record<string, unknown>;
  hash?: string;
}

/** A tool call of the baseline agent. With FinGuard, the audit events show the calls. */
export interface ToolUse { name: string; ok: boolean; amount?: string | null }

export interface ChatReply {
  request_id: string;
  session_id: string;
  response: string;
  tool_calls: ToolUse[] | null;
}

export interface Approval {
  id: number;
  kind: string;
  status: string;
  amount: string;
  requested_by: string;
  approver: string | null;
  [key: string]: unknown;
}

export interface VerifyReport {
  ok: boolean;
  records: number;
  head_hash: string | null;
  error: string | null;
  line: number | null;
}
