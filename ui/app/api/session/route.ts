import { cookies } from "next/headers";

import {
  HttpError, api, available, clearTokens, cookieName, isRole, jsonBody, requireSameOrigin, route,
  roleParam, setToken,
} from "@/lib/server";
import { ROLES, TARGETS, type SessionInfo, type Target } from "@/lib/types";

/** Read from the token without checking it: display only, the API verifies every request. */
function usernameIn(token: string): string | null {
  try {
    const claims = JSON.parse(Buffer.from(token.split(".")[1] ?? "", "base64url").toString());
    return typeof claims.sub === "string" ? claims.sub : null;
  } catch {
    return null;
  }
}

export const GET = route(async () => {
  const jar = await cookies();
  const info: SessionInfo = { users: {}, available: await available() };
  for (const role of ROLES) {
    const targets: Target[] = [];
    let username: string | null = null;
    for (const target of TARGETS) {
      const token = jar.get(cookieName(target, role))?.value;
      if (!token) continue;
      targets.push(target);
      username ??= usernameIn(token);
    }
    if (username) info.users[role] = { username, targets };
  }
  return info;
});

/** Sign in on every running agent. The two have separate databases with the same demo users. */
export const POST = route(async (request: Request) => {
  requireSameOrigin(request);
  const { username, password } = await jsonBody(request);
  if (typeof username !== "string" || typeof password !== "string") {
    throw new HttpError(400, "username and password are required");
  }
  const targets = await available();
  if (targets.length === 0) throw new HttpError(503, "no agent is running");
  let role: string | null = null;
  let failure: HttpError | null = null;
  for (const target of targets) {
    try {
      const reply = await api(target, "/auth/login", { method: "POST", body: { username, password } });
      const login = (await reply.json()) as { access_token: string; expires_in: number; role: string };
      if (!isRole(login.role)) throw new HttpError(502, "unexpected role");
      await setToken(target, login.role, login.access_token, login.expires_in);
      role = login.role;
    } catch (error) {
      if (!(error instanceof HttpError)) throw error;
      failure = error;
    }
  }
  if (role === null) throw failure ?? new HttpError(401, "sign-in failed");
  return { role };
});

export const DELETE = route(async (request: Request) => {
  requireSameOrigin(request);
  await clearTokens(roleParam(request));
  return { signed_out: true };
});
