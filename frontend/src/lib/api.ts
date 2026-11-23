/**
 * Talks to the CommerceLake API.
 *
 * Security model (matches the backend, see api/routers/auth.py):
 * - The access token lives ONLY in memory (this module), never in localStorage,
 *   so an injected script cannot read it from storage.
 * - The refresh token is an httpOnly cookie the browser sends to /auth/* only.
 * - Refresh tokens ROTATE and a reused one ends the whole login, so every refresh
 *   goes through ONE in-flight promise (parallel 401s, React StrictMode effects).
 */

export const API_URL = (process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000").replace(/\/$/, "");

export type Role = "viewer" | "operator" | "admin";

export interface User {
  id: number;
  email: string;
  full_name: string;
  role: Role;
  is_active: boolean;
  must_change_password: boolean;
  locked_until: string | null;
  last_login_at: string | null;
  created_at: string;
}

interface TokenResponse {
  access_token: string;
  expires_in: number;
  user: User;
}

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

let accessToken: string | null = null;
let refreshing: Promise<TokenResponse | null> | null = null;
const listeners = new Set<(session: TokenResponse | null) => void>();

export function onSessionChange(fn: (session: TokenResponse | null) => void) {
  listeners.add(fn);
  return () => listeners.delete(fn);
}

function setSession(session: TokenResponse | null) {
  accessToken = session?.access_token ?? null;
  listeners.forEach((fn) => fn(session));
}

async function readError(response: Response): Promise<string> {
  try {
    const body = await response.json();
    if (typeof body.detail === "string") return body.detail;
    if (Array.isArray(body.detail)) {
      return body.detail
        .map((d: { loc?: (string | number)[]; msg: string }) =>
          `${(d.loc ?? []).filter((l) => l !== "body" && l !== "query").join(".")}: ${d.msg}`)
        .join("; ");
    }
  } catch {
    /* not JSON */
  }
  return response.statusText || `Request failed (${response.status})`;
}

/** New access token from the refresh cookie. One call at a time. */
export function refreshSession(): Promise<TokenResponse | null> {
  if (!refreshing) {
    refreshing = fetch(`${API_URL}/auth/refresh`, { method: "POST", credentials: "include" })
      .then(async (r) => {
        const session = r.ok ? ((await r.json()) as TokenResponse) : null;
        setSession(session);
        return session;
      })
      .catch(() => {
        setSession(null);
        return null;
      })
      .finally(() => {
        refreshing = null;
      });
  }
  return refreshing;
}

export async function login(email: string, password: string): Promise<TokenResponse> {
  const r = await fetch(`${API_URL}/auth/login`, {
    method: "POST",
    credentials: "include",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email, password }),
  });
  if (!r.ok) throw new ApiError(r.status, await readError(r));
  const session = (await r.json()) as TokenResponse;
  setSession(session);
  return session;
}

export async function logout(): Promise<void> {
  try {
    await fetch(`${API_URL}/auth/logout`, { method: "POST", credentials: "include" });
  } finally {
    setSession(null);
  }
}

export async function changePassword(current: string, next: string): Promise<TokenResponse> {
  const r = await raw("/auth/change-password", {
    method: "POST",
    body: JSON.stringify({ current_password: current, new_password: next }),
    credentials: "include",
  });
  const session = (await r.json()) as TokenResponse;
  setSession(session);
  return session;
}

async function raw(path: string, init: RequestInit = {}, retried = false): Promise<Response> {
  const headers = new Headers(init.headers);
  if (accessToken) headers.set("Authorization", `Bearer ${accessToken}`);
  if (init.body && !headers.has("Content-Type")) headers.set("Content-Type", "application/json");
  let response: Response;
  try {
    response = await fetch(`${API_URL}${path}`, { ...init, headers });
  } catch {
    throw new ApiError(0, "Cannot reach the CommerceLake API. Is it running (make up)?");
  }
  if (response.status === 401 && !retried) {
    const session = await refreshSession();
    if (session) return raw(path, init, true);
  }
  if (!response.ok) throw new ApiError(response.status, await readError(response));
  return response;
}

export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const response = await raw(path, init);
  if (response.status === 204) return undefined as T;
  return (await response.json()) as T;
}

export const post = <T>(path: string, body?: unknown) =>
  api<T>(path, { method: "POST", body: body === undefined ? undefined : JSON.stringify(body) });
export const put = <T>(path: string, body: unknown) =>
  api<T>(path, { method: "PUT", body: JSON.stringify(body) });
export const patch = <T>(path: string, body: unknown) =>
  api<T>(path, { method: "PATCH", body: JSON.stringify(body) });

/** Download a file (CSV) with the user's token and save it under the server's name. */
export async function download(path: string, init: RequestInit = {}, fallbackName = "export.csv") {
  const response = await raw(path, init);
  const disposition = response.headers.get("Content-Disposition") ?? "";
  const name = /filename="([^"]+)"/.exec(disposition)?.[1] ?? fallbackName;
  const blob = await response.blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
  return name;
}

export function query(params: Record<string, string | number | boolean | null | undefined>) {
  const qs = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v !== null && v !== undefined && v !== "") qs.set(k, String(v));
  }
  const s = qs.toString();
  return s ? `?${s}` : "";
}
