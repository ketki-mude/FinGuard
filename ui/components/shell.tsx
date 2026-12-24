"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { Fragment, useEffect, useState, type ReactNode } from "react";

import { call } from "@/lib/client";
import type { Approval } from "@/lib/types";

import { Brand } from "./brand";
import { Icon } from "./icons";
import { SessionProvider, useSession } from "./session";
import { SignIn } from "./sign-in";

const PAGES = [
  { href: "/", label: "Chat", icon: "chat" },
  { href: "/approvals", label: "Approvals", icon: "approve" },
  { href: "/results", label: "Red-team results", icon: "chart" },
  { href: "/audit", label: "Audit log", icon: "log" },
] as const;
/** The recorded results are public; every other page needs a signed-in user. */
const PUBLIC = "/results";

export function Shell({ children }: { children: ReactNode }) {
  return <SessionProvider><Frame>{children}</Frame></SessionProvider>;
}

function Frame({ children }: { children: ReactNode }) {
  const path = usePathname();
  const { info, role, picking } = useSession();
  const user = info?.users[role];
  if (picking || (path !== PUBLIC && info && !user)) return <SignIn />;
  return (
    <div className="shell">
      <Sidebar path={path} />
      {/* A new user starts with empty pages: nothing of the previous role stays on screen. */}
      <Fragment key={user?.username}>
        {path === PUBLIC || user ? children : <main className="page"><div className="empty">Loading…</div></main>}
      </Fragment>
    </div>
  );
}

function Sidebar({ path }: { path: string }) {
  const { info } = useSession();
  const pending = usePending();
  const active = info?.available.includes("protected");
  return (
    <nav className="nav" aria-label="Main">
      <Brand />
      {PAGES.map((p) => (
        <Link key={p.href} href={p.href} aria-current={path === p.href ? "page" : undefined}>
          <Icon name={p.icon} />{p.label}
          {p.href === "/approvals" && pending > 0 && <span className="count">{pending}<span className="sr"> waiting</span></span>}
        </Link>
      ))}
      <footer>
        {info && (
          <div className={active ? "status on" : "status"}>
            <strong>{active ? "FinGuard is active" : "FinGuard is not running"}</strong>
            {active ? "Every tool call is checked and logged" : "Start the stack with --profile protected"}
          </div>
        )}
        <p>Northwind Community Bank is fictional. All data is synthetic.</p>
      </footer>
    </nav>
  );
}

/** How many requests wait for a supervisor. Only these two roles may read the queue. */
function usePending(): number {
  const { info, role } = useSession();
  const allowed = (role === "support_agent" || role === "supervisor") && !!info?.users[role]?.targets.includes("protected");
  const [count, setCount] = useState(0);
  useEffect(() => {
    setCount(0);
    if (!allowed) return;
    let current = true;
    const load = () => call<Approval[]>(`/api/approvals?role=${role}`)
      .then((all) => { if (current) setCount(all.filter((a) => a.status === "pending").length); })
      .catch(() => undefined);
    void load();
    const timer = setInterval(() => void load(), 5000);
    return () => { current = false; clearInterval(timer); };
  }, [allowed, role]);
  return count;
}
