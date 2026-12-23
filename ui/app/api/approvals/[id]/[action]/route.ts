import { HttpError, api, requireSameOrigin, roleParam, route } from "@/lib/server";

type Context = { params: Promise<{ id: string; action: string }> };

export const POST = route(async (request: Request, { params }: Context) => {
  requireSameOrigin(request);
  const { id, action } = await params;
  if (!/^\d{1,9}$/.test(id) || (action !== "approve" && action !== "reject")) {
    throw new HttpError(404, "not found");
  }
  const reply = await api("protected", `/approvals/${id}/${action}`, {
    role: roleParam(request), method: "POST",
  });
  return reply.json();
});
