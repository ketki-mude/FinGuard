import { HttpError, api, isRole, isTarget, jsonBody, requireSameOrigin, route } from "@/lib/server";

export const POST = route(async (request: Request) => {
  requireSameOrigin(request);
  const { target, role, message, session_id } = await jsonBody(request);
  if (!isTarget(target) || !isRole(role) || typeof message !== "string") {
    throw new HttpError(400, "invalid request");
  }
  const body = { message, session_id: typeof session_id === "string" ? session_id : null };
  return (await api(target, "/chat", { role, method: "POST", body })).json();
});
