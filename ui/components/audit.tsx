"use client";

import { useCallback, useEffect, useState } from "react";

import { call, message } from "@/lib/client";
import { CONTROLS, describe, intervened } from "@/lib/events";
import type { AuditEvent, VerifyReport } from "@/lib/types";

import { EventBadge } from "./event-badge";
import { PageHead, useSession } from "./session";

export function Audit() {
  const { role } = useSession();
  const supervisor = role === "supervisor";
  const [events, setEvents] = useState<AuditEvent[] | null>(null);
  const [report, setReport] = useState<VerifyReport | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [only, setOnly] = useState(false);
  const [control, setControl] = useState("");
  const [checking, setChecking] = useState(false);

  const load = useCallback(async () => {
    setError(null);
    try {
      setEvents(await call<AuditEvent[]>(`/api/events?role=${role}`));
    } catch (e) {
      setEvents([]);
      setError(message(e));
    }
  }, [role]);
  useEffect(() => { setReport(null); void load(); }, [load]);

  async function verify() {
    setChecking(true);
    setError(null);
    try {
      setReport(await call<VerifyReport>(`/api/audit/verify?role=${role}`));
      await load();
    } catch (e) {
      setReport(null);
      setError(message(e));
    }
    setChecking(false);
  }

  const shown = (events ?? []).filter((e) => (!only || intervened(e)) && (!control || e.control_id === control)).toReversed();
  return (
    <main className="page">
      <PageHead
        title="Audit log"
        about={supervisor ? "The latest 500 events of all users. Each record contains the hash of the one before it." : "Events from your own requests. A supervisor sees all users and can verify the log."}
      />
      {error && <div className="notice bad" role="alert">{error}</div>}
      {report && (
        <div className={`notice ${report.ok ? "good" : "bad"}`} role="status" data-testid="verify">
          <div>
            <strong>{report.ok ? "✓ The log is intact" : "✕ The log was changed"}</strong>
            <div>{report.ok
              ? `${report.records} records checked: the hash chain is complete, and there are no full card or Social Security numbers.`
              : `Line ${report.line ?? "?"}: ${report.error}`}</div>
            {report.head_hash && <div className="mono">Last hash: {report.head_hash}</div>}
          </div>
        </div>
      )}
      <div className="tools">
        <div className="seg" role="group" aria-label="Filter">
          <button type="button" aria-pressed={!only} onClick={() => setOnly(false)}>All events</button>
          <button type="button" aria-pressed={only} onClick={() => setOnly(true)}>Interventions</button>
        </div>
        <label className="small">Control{" "}
          <select className="btn" value={control} onChange={(e) => setControl(e.target.value)}>
            <option value="">Any</option>
            {Object.entries(CONTROLS).map(([id, name]) => <option key={id} value={id}>{id} {name}</option>)}
          </select>
        </label>
        <span className="spacer" />
        <button type="button" className="btn" onClick={() => void load()}>Refresh</button>
        {supervisor && <button type="button" className="btn primary" disabled={checking} onClick={() => void verify()}>{checking ? "Verifying…" : "Verify integrity"}</button>}
      </div>
      <div className="card table-wrap">
        {events === null ? <div className="empty">Loading…</div> : shown.length === 0 ? <div className="empty"><strong>No matching events</strong></div> : (
          <table>
            <thead><tr><th className="num">#</th><th>Time</th><th>Event</th><th>Decision</th>{supervisor && <th>User</th>}<th>Tool</th>{supervisor && <th>Details</th>}</tr></thead>
            <tbody>
              {shown.map((e) => (
                <tr key={e.seq}>
                  <td className="num muted">{e.seq}</td>
                  <td className="muted when">{new Date(e.ts).toLocaleString()}</td>
                  <td>{describe(e)}<div className="muted mono">{e.event}</div></td>
                  <td><EventBadge event={e} /></td>
                  {supervisor && <td>{e.actor?.username ?? ""}</td>}
                  <td className="mono">{e.tool ?? ""}</td>
                  {supervisor && <td>{e.detail && Object.keys(e.detail).length > 0 && <details><summary>Show</summary><pre className="mono">{JSON.stringify(e.detail, null, 2)}</pre></details>}</td>}
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </main>
  );
}
