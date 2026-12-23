import { decision } from "@/lib/events";
import type { AuditEvent } from "@/lib/types";

const MARK = { good: "✓", bad: "✕", warn: "!", info: "•", "": "" } as const;

export function EventBadge({ event }: { event: AuditEvent }) {
  const [label, tone] = decision(event);
  return (
    <span className={`badge ${tone}`}>
      {MARK[tone] && <span aria-hidden="true">{MARK[tone]}</span>}
      {event.control_id ? `${event.control_id} ` : ""}{label.toLowerCase()}
    </span>
  );
}
