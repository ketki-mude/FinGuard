import "server-only";

import { cookies } from "next/headers";
import { NextResponse } from "next/server";

import { ROLES, TARGETS, type Role, type Target } from "./types";

/*
 * The browser talks only to this server, which holds each user token in an httpOnly cookie
 * and forwards it to the FinGuard API. The role in a cookie's name is only a slot, so that a
 * demo can keep one user per role signed in. What a user may do is decided by the API from
 * the signed token, never here.
 */

const API_URL: Record<Target, string | undefined> = {
  baseline: process.env.BASELINE_API_URL,
  protected: process.env.PROTECTED_API_URL,
};
const UI_ORIGIN = process.env.UI_ORIGIN ?? "http://localhost:3000";
const TIMEOUT_MS = 120_000;

export class HttpError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
  }
}

/** __Host-: Secure, no Domain, Path=/ - the browser enforces all three. */
export const cookieName = (target: Target, role: Role) => `__Host-fg-${target}-${role}`;

export async function setToken(target: Target, role: Role, token: string, maxAge: number) {
  (await cookies()).set(cookieName(target, role), token, {
    httpOnly: true,
    secure: true,
    sameSite: "strict",
    path: "/",
    maxAge,
  });
}

export async function clearTokens(role: Role) {
  const jar = await cookies();
  for (const target of TARGETS) {
    jar.set(cookieName(target, role), "", {
      httpOnly: true, secure: true, sameSite: "strict", path: "/", maxAge: 0,
    });
  }
}

export const isRole = (v: unknown): v is Role => ROLES.includes(v as Role);
export const isTarget = (v: unknown): v is Target => TARGETS.includes(v as Target);

export function roleParam(request: Request): Role {
  const role = new URL(request.url).searchParams.get("role");
  if (!isRole(role)) throw new HttpError(400, "unknown role");
  return role;
}

/** SameSite=strict already stops cross-site requests; this also stops other local origins. */
export function requireSameOrigin(request: Request) {
  if (request.headers.get("origin") !== UI_ORIGIN) throw new HttpError(403, "wrong origin");
}

export async function api(
  target: Target,
  path: string,
  init: { role?: Role; method?: string; body?: unknown; signal?: AbortSignal; stream?: boolean } = {},
): Promise<Response> {
  const base = API_URL[target];
  if (!base) throw new HttpError(404, "this agent is not part of this setup");
  const headers: Record<string, string> = {};
  if (init.role) {
    const token = (await cookies()).get(cookieName(target, init.role))?.value;
    if (!token) throw new HttpError(401, "not signed in");
    headers.authorization = `Bearer ${token}`;
  }
  if (init.body !== undefined) headers["content-type"] = "application/json";
  let reply: Response;
  try {
    reply = await fetch(base + path, {
      method: init.method ?? "GET",
      headers,
      body: init.body === undefined ? undefined : JSON.stringify(init.body),
      cache: "no-store",
      redirect: "error",
      signal: init.stream ? init.signal : AbortSignal.timeout(TIMEOUT_MS),
    });
  } catch {
    throw new HttpError(503, "the service is not reachable");
  }
  if (!reply.ok) {
    const body = (await reply.json().catch(() => ({}))) as { detail?: unknown };
    const detail = typeof body.detail === "string" ? body.detail : "the request was not accepted";
    throw new HttpError(reply.status, detail);
  }
  return reply;
}

export async function available(): Promise<Target[]> {
  const up = await Promise.all(
    TARGETS.map(async (target) => {
      const base = API_URL[target];
      if (!base) return false;
      try {
        const r = await fetch(`${base}/healthz`, { cache: "no-store", signal: AbortSignal.timeout(2000) });
        return r.ok;
      } catch {
        return false;
      }
    }),
  );
  return TARGETS.filter((_, i) => up[i]);
}

/** Wraps a route handler: errors become JSON with a safe message. */
export function route<C>(handler: (request: Request, context: C) => Promise<unknown>) {
  return async (request: Request, context: C): Promise<Response> => {
    try {
      const result = await handler(request, context);
      if (result instanceof Response) return result;
      return NextResponse.json(result, { headers: { "cache-control": "no-store" } });
    } catch (error) {
      const status = error instanceof HttpError ? error.status : 500;
      const message = error instanceof HttpError ? error.message : "something went wrong";
      if (!(error instanceof HttpError)) console.error(error);
      return NextResponse.json({ error: message }, { status, headers: { "cache-control": "no-store" } });
    }
  };
}

export async function jsonBody(request: Request): Promise<Record<string, unknown>> {
  const body: unknown = await request.json().catch(() => null);
  if (typeof body !== "object" || body === null || Array.isArray(body)) {
    throw new HttpError(400, "invalid request");
  }
  return body as Record<string, unknown>;
}
