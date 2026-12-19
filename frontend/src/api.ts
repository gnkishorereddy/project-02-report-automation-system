type RequestOptions = RequestInit & { refreshSession?: boolean };

export class ApiError extends Error {
  constructor(message: string, readonly status: number) { super(message); }
}

let refresh: Promise<Response> | null = null;

export async function api<T>(path: string, { refreshSession = true, ...options }: RequestOptions = {}): Promise<T> {
  const headers = new Headers(options.headers);
  if (options.body && !(options.body instanceof FormData)) headers.set("Content-Type", "application/json");
  const request = () => fetch("/api/v1" + path, { ...options, headers, credentials: "same-origin" });
  let response = await request();
  if (response.status === 401 && refreshSession) {
    refresh ??= fetch("/api/v1/auth/refresh", { method: "POST", credentials: "same-origin" }).finally(() => { refresh = null; });
    if ((await refresh).ok) response = await request();
  }
  if (!response.ok) {
    const payload = await response.json().catch(() => ({}));
    const detail = payload.detail;
    if (response.status === 401 && refreshSession && path !== "/auth/me") window.dispatchEvent(new Event("workbench:expired"));
    throw new ApiError(typeof detail === "string" ? detail : detail?.[0]?.msg ?? "Check the input and try again.", response.status);
  }
  if (response.status === 204) return undefined as T;
  return (response.headers.get("content-type")?.includes("json") ? response.json() : response.text()) as Promise<T>;
}

export function post<T>(path: string, body?: unknown) {
  return api<T>(path, { method: "POST", body: body === undefined ? undefined : JSON.stringify(body) });
}
export const accountKey = ["account"] as const;
export const runKey = (id: string) => ["run", id] as const;
export const runsKey = ["runs"] as const;
export const projectKey = ["projects"] as const;
export const configKey = ["config"] as const;
