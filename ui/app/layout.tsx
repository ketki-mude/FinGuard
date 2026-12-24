import type { Metadata } from "next";
import { headers } from "next/headers";
import type { ReactNode } from "react";

import { Shell } from "@/components/shell";

import "@fontsource-variable/inter/index.css";
import "./globals.css";

export const metadata: Metadata = { title: "FinGuard Security Console", description: "Security gateway for a banking AI agent" };

export default async function Layout({ children }: { children: ReactNode }) {
  await headers(); // render per request: the CSP nonce must be fresh
  return <html lang="en"><body><Shell>{children}</Shell></body></html>;
}
