import { api, roleParam, route } from "@/lib/server";

export const GET = route(async (request: Request) =>
  (await api("protected", "/audit/verify", { role: roleParam(request) })).json(),
);
