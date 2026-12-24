import { decision } from "@/lib/events";
import type { AuditEvent } from "@/lib/types";

import type { IconName } from "./icons";

export function EventBadge({ event }: { event: AuditEvent }) {
  const [label, tone] = decision(event);
  return <span className={`badge ${tone}`}>{label}{event.control_id ? ` · ${event.control_id}` : ""}</span>;
}

const ICONS: Record<string, IconName> = {
  allow: "tick", block: "cross", quarantine: "hidden", hold: "clock", redact: "lock", filter: "lock", neutralize: "erase",
};
export const eventIcon = (e: AuditEvent): IconName => ICONS[e.decision] ?? "log";
