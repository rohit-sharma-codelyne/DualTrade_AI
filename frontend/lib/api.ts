// API client. The JWT is held in sessionStorage (cleared when the tab closes). MT5 credentials
// are only ever sent to the backend in add/edit account requests and are never stored client-side.
// Set NEXT_PUBLIC_API_URL=same (or empty) when sharing via a single public tunnel + Next rewrites.
const rawApi = process.env.NEXT_PUBLIC_API_URL;
export const API_URL = !rawApi || rawApi === "same" ? "" : rawApi;

export function wsBaseUrl(): string {
  if (process.env.NEXT_PUBLIC_WS_URL) return process.env.NEXT_PUBLIC_WS_URL;
  if (API_URL) return API_URL.replace(/^http/, "ws");
  if (typeof window !== "undefined") {
    return `${window.location.protocol === "https:" ? "wss" : "ws"}://${window.location.host}`;
  }
  return "ws://localhost:3000";
}

/** @deprecated Prefer wsBaseUrl() for tunnel/same-origin; kept for imports. */
export const WS_URL = API_URL ? API_URL.replace(/^http/, "ws") : "ws://localhost:3000";

const TOKEN_KEY = "dt_token";

export function getToken(): string | null {
  if (typeof window === "undefined") return null;
  return window.sessionStorage.getItem(TOKEN_KEY);
}
export function setToken(t: string | null) {
  if (t) window.sessionStorage.setItem(TOKEN_KEY, t);
  else window.sessionStorage.removeItem(TOKEN_KEY);
}

export class ApiError extends Error {
  status: number;
  errors: string[];
  constructor(status: number, errors: string[]) {
    super(errors.join("; "));
    this.status = status;
    this.errors = errors;
  }
}

function extractErrors(detail: unknown): string[] {
  if (!detail) return ["Request failed"];
  if (typeof detail === "string") return [detail];
  if (Array.isArray(detail)) return detail.map((d) => (typeof d === "string" ? d : d?.msg ?? JSON.stringify(d)));
  if (typeof detail === "object" && detail !== null && "errors" in detail) return (detail as { errors: string[] }).errors;
  return [JSON.stringify(detail)];
}

export async function api<T = any>(
  path: string,
  opts: { method?: string; body?: unknown; idempotencyKey?: string; raw?: boolean } = {},
): Promise<T> {
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  const token = getToken();
  if (token) headers.Authorization = `Bearer ${token}`;
  if (opts.idempotencyKey) headers["Idempotency-Key"] = opts.idempotencyKey;
  const res = await fetch(`${API_URL}${path}`, {
    method: opts.method ?? (opts.body !== undefined ? "POST" : "GET"),
    headers,
    body: opts.body !== undefined ? JSON.stringify(opts.body) : undefined,
    cache: "no-store",
  });
  if (res.status === 401 && typeof window !== "undefined" && !path.startsWith("/api/auth/login")) {
    setToken(null);
    if (!window.location.pathname.startsWith("/login")) window.location.href = "/login?expired=1";
  }
  if (opts.raw) return res as unknown as T;
  const text = await res.text();
  const data = text ? JSON.parse(text) : null;
  if (!res.ok) throw new ApiError(res.status, extractErrors(data?.detail ?? data));
  return data as T;
}

export async function download(path: string, filename: string) {
  const res = await api<Response>(path, { raw: true });
  if (!res.ok) throw new ApiError(res.status, ["Export failed"]);
  const blob = await res.blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url);
}

export function newIdempotencyKey(): string {
  return crypto.randomUUID();
}
