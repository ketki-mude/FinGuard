"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import type { ReactNode } from "react";

import { Icon } from "./icons";
import { RoleSwitcher, SessionProvider } from "./session";

const PAGES = [
  { href: "/", label: "Chat", icon: "chat" },
  { href: "/approvals", label: "Approvals", icon: "check" },
  { href: "/results", label: "Red-team results", icon: "chart" },
  { href: "/audit", label: "Audit log", icon: "log" },
] as const;

export function Shell({ children }: { children: ReactNode }) {
  const path = usePathname();
  return (
    <SessionProvider>
      <div className="shell">
        <nav className="nav" aria-label="Main">
          <div className="brand">
            <Icon name="shield" size={28} />
            <span><strong>FinGuard</strong><span className="muted small">Security Console</span></span>
          </div>
          {PAGES.map((p) => (
            <Link key={p.href} href={p.href} aria-current={path === p.href ? "page" : undefined}>
              <Icon name={p.icon} />{p.label}
            </Link>
          ))}
          <footer className="muted small">Northwind Community Bank is fictional. All data is synthetic.</footer>
        </nav>
        <div className="main">
          <header className="top"><RoleSwitcher /></header>
          {children}
        </div>
      </div>
    </SessionProvider>
  );
}
