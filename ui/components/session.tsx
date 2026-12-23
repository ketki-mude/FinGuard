"use client";

import { Fragment, createContext, useCallback, useContext, useEffect, useMemo, useState, type FormEvent, type ReactNode } from "react";

import { call, message } from "@/lib/client";
import { DEFAULT_USER, ROLES, ROLE_LABEL, type Role, type SessionInfo } from "@/lib/types";

interface Session {
  info: SessionInfo | null;
  role: Role;
  setRole: (role: Role) => void;
  refresh: () => Promise<void>;
  signOut: () => Promise<void>;
}

const Context = createContext<Session | null>(null);

export function useSession(): Session {
  const session = useContext(Context);
  if (!session) throw new Error("useSession outside SessionProvider");
  return session;
}

export function SessionProvider({ children }: { children: ReactNode }) {
  const [info, setInfo] = useState<SessionInfo | null>(null);
  const [role, setRole] = useState<Role>("customer");

  const refresh = useCallback(async () => {
    setInfo(await call<SessionInfo>("/api/session").catch(() => ({ users: {}, available: [] })));
  }, []);
  const signOut = useCallback(async () => {
    await call(`/api/session?role=${role}`, "DELETE").catch(() => undefined);
    await refresh();
  }, [role, refresh]);

  useEffect(() => { void refresh(); }, [refresh]);

  const value = useMemo(() => ({ info, role, setRole, refresh, signOut }), [info, role, refresh, signOut]);
  return <Context value={value}>{children}</Context>;
}

export function RoleSwitcher() {
  const { info, role, setRole, signOut } = useSession();
  const user = info?.users[role];
  return (
    <>
      <div className="seg" role="group" aria-label="Role">
        {ROLES.map((r) => (
          <button key={r} type="button" aria-pressed={r === role} onClick={() => setRole(r)}>
            <span className={info?.users[r] ? "dot on" : "dot"} aria-hidden="true" />
            {ROLE_LABEL[r]}
          </button>
        ))}
      </div>
      {user ? (
        <div className="row">
          <span className="muted">Signed in as <strong data-testid="username">{user.username}</strong></span>
          <button type="button" className="btn quiet" onClick={() => void signOut()}>Sign out</button>
        </div>
      ) : <span className="muted">Not signed in</span>}
    </>
  );
}

/** Shows its children once the selected role is signed in, and the sign-in form until then. */
export function RequireSignIn({ children }: { children: ReactNode }) {
  const { info, role } = useSession();
  if (!info) return <div className="empty">Loading…</div>;
  if (!info.users[role]) return <SignIn key={role} />;
  // A new user starts with empty pages: nothing of the previous role stays on screen.
  return <Fragment key={info.users[role].username}>{children}</Fragment>;
}

function SignIn() {
  const { info, role, setRole, refresh } = useSession();
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    setBusy(true);
    setError(null);
    try {
      const body = { username: form.get("username"), password: form.get("password") };
      const reply = await call<{ role: Role }>("/api/session", "POST", body);
      setRole(reply.role);
      await refresh();
    } catch (e) {
      setError(message(e));
      setBusy(false);
    }
  }

  return (
    <div className="card pad signin">
      <h1>Sign in as {ROLE_LABEL[role].toLowerCase()}</h1>
      <p className="muted">Demo users of the fictional Northwind Community Bank. All data is synthetic.</p>
      <form onSubmit={(e) => void submit(e)}>
        <div className="field">
          <label htmlFor="username">Username</label>
          <input id="username" name="username" className="input" defaultValue={DEFAULT_USER[role]} autoComplete="username" required maxLength={64} />
        </div>
        <div className="field">
          <label htmlFor="password">Password</label>
          <input id="password" name="password" type="password" className="input" autoComplete="current-password" required maxLength={256} />
          <span className="muted small">The DEMO_USER_PASSWORD value from your .env file.</span>
        </div>
        {error && <div className="notice bad" role="alert">{error}</div>}
        <button className="btn primary" disabled={busy || info?.available.length === 0}>{busy ? "Signing in…" : "Sign in"}</button>
        {info?.available.length === 0 && <div className="notice bad">No agent is running. Start the stack and reload.</div>}
      </form>
    </div>
  );
}
