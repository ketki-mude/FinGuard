export class ApiError extends Error {
  constructor(readonly status: number, message: string) { super(message); }
}

export async function call<T>(path: string, method = "GET", body?: unknown): Promise<T> {
  const reply = await fetch(path, {
    method,
    headers: body === undefined ? undefined : { "content-type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const data = await reply.json().catch(() => ({ error: "The server sent an invalid reply." }));
  if (!reply.ok) throw new ApiError(reply.status, data.error ?? "The request failed.");
  return data as T;
}

export const message = (error: unknown) => {
  const text = error instanceof Error ? error.message : "Something went wrong";
  return `${text.charAt(0).toUpperCase()}${text.slice(1)}`;
};
export const time = (iso: string) => new Date(iso).toLocaleTimeString([], { hour12: false });
