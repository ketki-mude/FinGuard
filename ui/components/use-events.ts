"use client";

import { useEffect, useState } from "react";

import type { AuditEvent, Role } from "@/lib/types";

const KEEP = 300;

/** Live audit events for the signed-in user, oldest first. */
export function useEvents(role: Role, enabled: boolean) {
  const [events, setEvents] = useState<AuditEvent[]>([]);
  const [live, setLive] = useState(false);

  useEffect(() => {
    setEvents([]);
    setLive(false);
    if (!enabled) return;
    const source = new EventSource(`/api/events/stream?role=${role}`);
    source.onopen = () => setLive(true);
    source.onerror = () => setLive(false); // the browser reconnects and resumes by itself
    source.onmessage = (m) => {
      const event = JSON.parse(m.data) as AuditEvent;
      setEvents((old) => (old.some((e) => e.seq === event.seq) ? old : [...old, event].slice(-KEEP)));
    };
    return () => source.close();
  }, [role, enabled]);

  return { events, live };
}
