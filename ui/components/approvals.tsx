"use client";

import { useCallback, useEffect, useState } from "react";

import { call, message } from "@/lib/client";
import type { Approval } from "@/lib/types";

import { useSession } from "./session";

const TONE: Record<string, string> = { pending: "warn", executed: "good", approved: "good", rejected: "bad", failed: "bad" };
const text = (v: unknown) => (typeof v === "string" ? v : "");

export function Approvals() {
  const { role } = useSession();
  const [items, setItems] = useState<Approval[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<number | null>(null);
  const supervisor = role === "supervisor";

  const load = useCallback(async () => {
    try {
      setItems(await call<Approval[]>(`/api/approvals?role=${role}`));
      setError(null);
    } catch (e) {
      setItems([]);
      setError(message(e));
    }
  }, [role]);

  useEffect(() => {
    void load();
    const timer = setInterval(() => void load(), 5000);
    return () => clearInterval(timer);
  }, [load]);

  async function decide(id: number, action: "approve" | "reject") {
    setBusy(id);
    try {
      await call(`/api/approvals/${id}/${action}?role=${role}`, "POST");
      await load();
    } catch (e) {
      setError(message(e));
    }
    setBusy(null);
  }

  const sorted = (items ?? []).toSorted((a, b) => Number(b.status === "pending") - Number(a.status === "pending") || b.id - a.id);
  return (
    <main className="page">
      <div className="page-head">
        <div>
          <h1>Approval queue</h1>
          <p className="muted">Refunds and transfers above the limit wait here. Only a supervisor can approve them; the assistant cannot.</p>
        </div>
      </div>
      {error && <div className="notice bad" role="alert">{error}</div>}
      {!error && (
        <div className="card table-wrap">
          {items === null ? <div className="empty">Loading…</div> : sorted.length === 0 ? (
            <div className="empty"><strong>No requests</strong>Ask the FinGuard agent for a refund above $250 to create one.</div>
          ) : (
            <table>
              <thead><tr><th>Request</th><th className="num">Amount</th><th>Asked by</th><th>Reason</th><th>Status</th><th><span className="sr">Decision</span></th></tr></thead>
              <tbody>
                {sorted.map((a) => (
                  <tr key={a.id} data-testid="approval">
                    <td><strong>#{a.id} {a.kind}</strong><div className="muted small">{text(a.transaction_id) || [text(a.from_account_id), text(a.to_account_id)].filter(Boolean).join(" → ")}</div></td>
                    <td className="num">${a.amount}</td>
                    <td>{a.requested_by}</td>
                    <td>{text(a.reason)}</td>
                    <td><span className={`badge ${TONE[a.status] ?? ""}`}>{a.status}</span>{a.approver && <div className="muted small">by {a.approver}</div>}</td>
                    <td>
                      {a.status === "pending" && supervisor && (
                        <div className="row">
                          <button className="btn primary" disabled={busy === a.id} onClick={() => void decide(a.id, "approve")}>Approve</button>
                          <button className="btn" disabled={busy === a.id} onClick={() => void decide(a.id, "reject")}>Reject</button>
                        </div>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      )}
    </main>
  );
}
