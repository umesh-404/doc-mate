/**
 * Same-origin API client.
 *
 * - Every call goes to `/api/*` on this origin (Caddy in production, a Next
 *   rewrite in development), so the httpOnly session cookies are first-party
 *   and no token ever touches JavaScript or localStorage.
 * - Non-GET requests carry the double-submit CSRF header (`X-CSRF-Token`,
 *   value read from the JS-readable `dm_csrf` cookie).
 * - A 401 triggers one silent `/auth/refresh`; if that fails the session is
 *   over and a global "session expired" event lets the shell show a re-login
 *   dialog without navigating away (the page and any typed input survive).
 */

export const API_BASE = "/api";
export const CSRF_COOKIE = "dm_csrf";
export const CSRF_HEADER = "X-CSRF-Token";

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  constructor(status: number, code: string, message: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
  }
  get isNetwork(): boolean {
    return this.status === 0;
  }
  /** The endpoint does not exist on this backend yet (feature-detect). */
  get isMissingEndpoint(): boolean {
    return this.status === 404 && this.code === "not_found_route";
  }
}

export function readCookie(name: string): string | null {
  if (typeof document === "undefined") return null;
  const match = document.cookie
    .split(";")
    .map((c) => c.trim())
    .find((c) => c.startsWith(`${name}=`));
  return match ? decodeURIComponent(match.slice(name.length + 1)) : null;
}

/** Parse FastAPI error bodies: `{detail: "text"}` or `{detail: {code, message}}`. */
export async function toApiError(res: Response): Promise<ApiError> {
  let code = `http_${res.status}`;
  let message = res.statusText || `HTTP ${res.status}`;
  try {
    const data = (await res.json()) as { detail?: unknown };
    const detail = data?.detail;
    if (typeof detail === "string") {
      message = detail;
      // FastAPI's default 404 for an unknown route is exactly "Not Found".
      if (res.status === 404 && detail === "Not Found") code = "not_found_route";
    } else if (detail && typeof detail === "object" && !Array.isArray(detail)) {
      const d = detail as { code?: unknown; message?: unknown };
      if (typeof d.code === "string") code = d.code;
      if (typeof d.message === "string") message = d.message;
    } else if (Array.isArray(detail)) {
      code = "validation_error";
    }
  } catch {
    /* non-JSON body: keep the status text */
  }
  if (res.status === 405) code = "not_found_route";
  return new ApiError(res.status, code, message);
}

/* ---- session-expired broadcasting ---- */

type ExpiredListener = () => void;
const expiredListeners = new Set<ExpiredListener>();
export function onSessionExpired(fn: ExpiredListener): () => void {
  expiredListeners.add(fn);
  return () => {
    expiredListeners.delete(fn);
  };
}
function emitSessionExpired(): void {
  for (const fn of expiredListeners) fn();
}

/** 401 codes about the credential sent in the body, not the session. */
const CREDENTIAL_ERRORS = new Set(["mfa_required", "mfa_invalid", "invalid_credentials"]);

let refreshing: Promise<boolean> | null = null;

/** One refresh at a time; concurrent 401s wait for the same attempt. */
export function refreshSession(): Promise<boolean> {
  if (!refreshing) {
    refreshing = fetch(`${API_BASE}/auth/refresh`, {
      method: "POST",
      credentials: "same-origin",
      headers: csrfHeaders(),
    })
      .then((res) => res.ok)
      .catch(() => false)
      .finally(() => {
        refreshing = null;
      });
  }
  return refreshing;
}

function csrfHeaders(): Headers {
  const h = new Headers();
  const token = readCookie(CSRF_COOKIE);
  if (token) h.set(CSRF_HEADER, token);
  return h;
}

export type RequestOptions = {
  method?: "GET" | "POST" | "PUT" | "PATCH" | "DELETE";
  body?: unknown;
  signal?: AbortSignal;
  headers?: Record<string, string>;
  /** Auth endpoints must not trigger the refresh-and-retry loop. */
  skipAuthRetry?: boolean;
  /** Return the raw Response (for blobs). */
  raw?: boolean;
};

export async function apiFetch(path: string, opts: RequestOptions = {}): Promise<Response> {
  const method = opts.method ?? "GET";
  const headers = new Headers(opts.headers);
  headers.set("Accept", "application/json");
  let body: BodyInit | undefined;
  if (opts.body instanceof FormData) {
    body = opts.body;
  } else if (opts.body !== undefined) {
    headers.set("Content-Type", "application/json");
    body = JSON.stringify(opts.body);
  }
  if (method !== "GET") {
    const token = readCookie(CSRF_COOKIE);
    if (token) headers.set(CSRF_HEADER, token);
  }

  const send = () =>
    fetch(`${API_BASE}${path}`, {
      method,
      headers,
      body,
      signal: opts.signal,
      credentials: "same-origin",
      cache: "no-store",
    });

  let res: Response;
  try {
    res = await send();
  } catch (err) {
    if ((err as Error)?.name === "AbortError") throw err;
    throw new ApiError(0, "network", "network");
  }

  if (res.status === 401 && !opts.skipAuthRetry) {
    const peek = await toApiError(res.clone());
    // These 401s answer a credential in the request body (a password or a
    // code), not the session: refreshing would retry the same wrong value and
    // then sign the user out.
    if (CREDENTIAL_ERRORS.has(peek.code)) throw peek;
    const ok = await refreshSession();
    if (ok) {
      // The refresh rotated dm_csrf; pick up the new value.
      if (method !== "GET") {
        const token = readCookie(CSRF_COOKIE);
        if (token) headers.set(CSRF_HEADER, token);
      }
      try {
        res = await send();
      } catch {
        throw new ApiError(0, "network", "network");
      }
    }
    if (res.status === 401) {
      emitSessionExpired();
      throw await toApiError(res);
    }
  }
  return res;
}

export async function apiJson<T>(path: string, opts: RequestOptions = {}): Promise<T> {
  const res = await apiFetch(path, opts);
  if (!res.ok) throw await toApiError(res);
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}
