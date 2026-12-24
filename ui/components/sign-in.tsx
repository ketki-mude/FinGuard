"use client";

import Link from "next/link";
import { useState, type FormEvent } from "react";

import { call, message } from "@/lib/client";
import { DEFAULT_USER, ROLES, ROLE_LABEL, type Role } from "@/lib/types";

import { Brand } from "./brand";
import { Icon, type IconName } from "./icons";
import { useSession } from "./session";

const ABOUT: Record<Role, { icon: IconName; can: string; cannot: string }> = {
  customer: { icon: "person", can: "view own accounts, freeze own card, ask for refunds", cannot: "see other customers, or move large amounts without approval" },
  support_agent: { icon: "headset", can: "look up customers, see masked card data, request refunds", cannot: "approve refunds or see full card numbers" },
  fraud_analyst: { icon: "search", can: "review transactions and freeze any card", cannot: "issue refunds or transfer funds" },
  supervisor: { icon: "approve", can: "approve or reject refunds and transfers", cannot: "approve their own requests or change the audit log" },
};

export function SignIn() {
  const { info, role, setRole, setPicking, refresh } = useSession();
  const [picked, setPicked] = useState<Role>(role);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const signedIn = info?.users[picked];
  const down = info?.available.length === 0;

  function enter(as: Role) {
    setRole(as);
    setPicking(false);
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (signedIn) return enter(picked);
    const form = new FormData(event.currentTarget);
    setBusy(true);
    setError(null);
    try {
      const body = { username: form.get("username"), password: form.get("password") };
      const reply = await call<{ role: Role }>("/api/session", "POST", body);
      await refresh();
      enter(reply.role);
    } catch (e) {
      setError(message(e));
      setBusy(false);
    }
  }

  return (
    <div className="signin">
      <section className="hero">
        <Brand />
        <p className="headline">A security gateway for AI agents that can move money.</p>
        <p>Send the same message to an unprotected banking agent and to one behind FinGuard, and watch each attack succeed or get blocked.</p>
        <ol>
          <li><span className="step red">1</span>Pick a role and run an attack scenario</li>
          <li><span className="step green">2</span>See every block, redaction and approval live</li>
          <li><span className="step blue">3</span><Link href="/results" onClick={() => setPicking(false)}>Compare red-team results across four models</Link></li>
        </ol>
        <footer>Northwind Community Bank is fictional. All customers, cards and transactions are synthetic.</footer>
      </section>
      <main>
        <h1>Choose a role to sign in</h1>
        <p className="muted">Each role sees different data and tools. FinGuard enforces this in code, not in the prompt.</p>
        <form onSubmit={(e) => void submit(e)}>
          <fieldset className="roles">
            <legend className="sr">Role</legend>
            {ROLES.map((r) => (
              <label key={r} className={`card role-card ${r}`}>
                <input type="radio" name="role" className="sr" value={r} checked={picked === r} aria-label={ROLE_LABEL[r]}
                  aria-describedby={`about-${r}`} onChange={() => { setPicked(r); setError(null); }} />
                <span className="role-name">
                  <span className="tile-icon"><Icon name={ABOUT[r].icon} size={20} /></span>
                  <strong>{ROLE_LABEL[r]}</strong>
                  {info?.users[r] && <span className="badge good">Signed in</span>}
                  {picked === r && <span className="selected">Selected</span>}
                </span>
                <span id={`about-${r}`}>
                  <span className="can"><strong>Can</strong> {ABOUT[r].can}</span>
                  <span className="cannot"><strong>Can&apos;t</strong> {ABOUT[r].cannot}</span>
                </span>
              </label>
            ))}
          </fieldset>
          <div className="card credentials">
            {signedIn ? (
              <p>You are already signed in as <strong>{signedIn.username}</strong>.</p>
            ) : (
              <>
                <div className="field">
                  <label htmlFor="username">Username</label>
                  <input key={picked} id="username" name="username" className="input" defaultValue={DEFAULT_USER[picked]} autoComplete="username" required maxLength={64} />
                </div>
                <div className="field">
                  <label htmlFor="password">Password</label>
                  <input id="password" name="password" type="password" className="input" placeholder="DEMO_USER_PASSWORD from .env" autoComplete="current-password" required maxLength={256} />
                </div>
              </>
            )}
            <button className="btn primary" disabled={busy || down}>
              {busy ? "Signing in…" : `${signedIn ? "Continue" : "Sign in"} as ${ROLE_LABEL[picked].toLowerCase()}`}
            </button>
          </div>
          {error && <div className="notice bad" role="alert">{error}</div>}
          {down && <div className="notice bad" role="alert">No agent is running. Start the stack and reload the page.</div>}
        </form>
      </main>
    </div>
  );
}
