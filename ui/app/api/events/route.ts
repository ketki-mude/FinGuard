import { api, roleParam, route } from "@/lib/server";

export const GET = route(async (request: Request) =>
  (await api("protected", "/security/events?limit=500", { role: roleParam(request) })).json(),
);
