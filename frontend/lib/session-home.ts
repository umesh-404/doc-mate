import type { Role } from "@/lib/api/types";

export function homeFor(role: Role): string {
  if (role === "doctor") return "/doctor";
  if (role === "admin") return "/admin";
  return "/reception";
}

/**
 * The `next=` target after sign-in, or null when it is not a path on this
 * site. A plain prefix check is not enough: browsers treat `\` like `/` and
 * drop tabs and newlines, so `/\evil.example` and `/\t/evil.example` both
 * become `//evil.example` (another site). Resolve it as the browser would
 * and keep it only if the origin does not change.
 */
export function safeNext(raw: string | null): string | null {
  if (!raw || !raw.startsWith("/") || /[\\\u0000-\u001f\u007f]/.test(raw)) return null;
  const base = "https://docmate.invalid";
  let url: URL;
  try {
    url = new URL(raw, base);
  } catch {
    return null;
  }
  if (url.origin !== base) return null;
  const path = `${url.pathname}${url.search}${url.hash}`;
  if (path.startsWith("//") || path === "/login" || path.startsWith("/login/") || path.startsWith("/login?")) return null;
  return path;
}
