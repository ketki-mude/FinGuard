import { api, roleParam, route } from "@/lib/server";

export const dynamic = "force-dynamic";

/** Passes FinGuard's server-sent events through. A reconnecting browser says where it was. */
export const GET = route(async (request: Request) => {
  const last = Number(request.headers.get("last-event-id") ?? "-1");
  const after = Number.isInteger(last) && last >= 0 ? last : -1;
  const upstream = await api("protected", `/security/events/stream?after=${after}`, {
    role: roleParam(request),
    signal: request.signal,
    stream: true,
  });
  return new Response(upstream.body, {
    headers: { "content-type": "text/event-stream", "cache-control": "no-store", "x-accel-buffering": "no" },
  });
});
