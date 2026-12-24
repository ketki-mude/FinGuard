"use client";

import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";

import { call } from "@/lib/client";
import { ROLE_LABEL, type Role, type SessionInfo } from "@/lib/types";

interface Session {
  info: SessionInfo | null;
  role: Role;
  setRole: (role: Role) => void;
  /** The role page is open, although a user is signed in. */
  picking: boolean;
  setPicking: (open: boolean) => void;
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
  const [picking, setPicking] = useState(false);

  const refresh = useCallback(async () => {
    setInfo(await call<SessionInfo>("/api/session").catch(() => ({ users: {}, available: [] })));
  }, []);
  const signOut = useCallback(async () => {
    await call(`/api/session?role=${role}`, "DELETE").catch(() => undefined);
    await refresh();
  }, [role, refresh]);

  useEffect(() => { void refresh(); }, [refresh]);

  const value = useMemo(
    () => ({ info, role, setRole, picking, setPicking, refresh, signOut }),
    [info, role, picking, refresh, signOut],
  );
  return <Context value={value}>{children}</Context>;
}

function initials(username: string): string {
  const parts = username.split(/[.-]/).filter((p) => /^[a-z]/i.test(p));
  return (parts.length > 1 ? parts.map((p) => p[0]).join("") : username).slice(0, 2).toUpperCase();
}

function UserMenu() {
  const { info, role, setPicking, signOut } = useSession();
  const user = info?.users[role];
  if (!info) return null;
  if (!user) return <button type="button" className="btn" onClick={() => setPicking(true)}>Sign in</button>;
  return (
    <>
      <button type="button" className="user-pill" title="Switch role" onClick={() => setPicking(true)}>
        <span className="avatar" aria-hidden="true">{initials(user.username)}</span>
        <strong data-testid="username">{user.username}</strong>
        <span className={`role ${role}`}>{ROLE_LABEL[role]}</span>
        <span className="sr">Switch role</span>
      </button>
      <button type="button" className="btn" onClick={() => void signOut()}>Sign out</button>
    </>
  );
}

/** Title, one-sentence explanation, the page's own controls, and the signed-in user. */
export function PageHead({ title, about, children }: { title: string; about: ReactNode; children?: ReactNode }) {
  return (
    <header className="page-head">
      <div><h1>{title}</h1><p className="muted">{about}</p></div>
      <div className="tools">{children}<UserMenu /></div>
    </header>
  );
}
