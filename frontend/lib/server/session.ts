import "server-only";
import { cookies } from "next/headers";
import type { SessionUser } from "@/lib/api/types";

/**
 * Server-side session check for protected layouts.
 *
 * Calls the API's `/auth/me` from the Next server with the incoming cookies.
 * The API base is runtime configuration (API_INTERNAL_URL, e.g.
 * http://api:8000 inside the compose network), so one image serves every
 * environment. Returns:
 *   - a user when the session is valid,
 *   - null when the API says the session is not valid (401/403),
 *   - "unknown" when the API cannot be asked (no URL configured, network
 *     error); the client then resolves the session itself.
 */
export async function getServerUser(): Promise<SessionUser | null | "unknown"> {
  const base = (process.env.API_INTERNAL_URL ?? process.env.API_PROXY_TARGET ?? "").replace(/\/$/, "");
  const store = await cookies();
  if (!store.get("dm_access") && !store.get("dm_csrf")) return null;
  if (!base) return "unknown";
  try {
    const res = await fetch(`${base}/auth/me`, {
      headers: { cookie: store.toString(), accept: "application/json" },
      cache: "no-store",
      signal: AbortSignal.timeout(4000),
    });
    if (res.status === 401 || res.status === 403) return null;
    if (!res.ok) return "unknown";
    return (await res.json()) as SessionUser;
  } catch {
    return "unknown";
  }
}

export function hospitalName(): string | null {
  return process.env.HOSPITAL_NAME?.trim() || null;
}
