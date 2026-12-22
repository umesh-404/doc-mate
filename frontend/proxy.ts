import { NextResponse, type NextRequest } from "next/server";
import { buildCsp, newNonce } from "@/lib/csp";

/**
 * Coarse server-side route protection (Next 16 "proxy", formerly middleware).
 *
 * - Protected areas need a session cookie: `dm_access`, or `dm_csrf` (set
 *   alongside the refresh cookie, so an expired access token can still be
 *   refreshed by the login page). No cookie: redirect to /login?next=...
 * - The role claim in the access token is read (not verified) only to send a
 *   user to the right home instead of a page they cannot use. The API
 *   verifies every request; the (app) layout verifies the session again by
 *   calling /auth/me.
 * - /design-system exists only in development.
 * - Every response it handles carries the nonce-based Content-Security-Policy
 *   (lib/csp.ts). Next reads the nonce from the request's CSP header and
 *   applies it to its scripts. Caddy only adds a default CSP to responses
 *   that have none (static files), so each response has exactly one policy.
 */

const PROTECTED = ["/reception", "/doctor", "/admin", "/account"];

function roleFromJwt(token: string | undefined): string | null {
  if (!token) return null;
  const part = token.split(".")[1];
  if (!part) return null;
  try {
    const json = atob(part.replace(/-/g, "+").replace(/_/g, "/"));
    const role = (JSON.parse(json) as { role?: unknown }).role;
    return typeof role === "string" ? role : null;
  } catch {
    return null;
  }
}

function homeFor(role: string | null): string {
  if (role === "doctor") return "/doctor";
  if (role === "admin") return "/admin";
  if (role === "reception") return "/reception";
  return "/login";
}

function withCsp(response: NextResponse, csp: string): NextResponse {
  response.headers.set("Content-Security-Policy", csp);
  return response;
}

export function proxy(request: NextRequest) {
  const { pathname, search } = request.nextUrl;
  const nonce = newNonce();
  const csp = buildCsp(nonce, { dev: process.env.NODE_ENV === "development" });
  const headers = new Headers(request.headers);
  headers.set("x-dm-path", `${pathname}${search}`);
  headers.set("x-nonce", nonce);
  headers.set("Content-Security-Policy", csp);

  if (pathname.startsWith("/design-system") && process.env.NODE_ENV === "production") {
    return withCsp(NextResponse.rewrite(new URL("/not-found-page", request.url), { request: { headers } }), csp);
  }

  const access = request.cookies.get("dm_access")?.value;
  const hasSession = Boolean(access || request.cookies.get("dm_csrf")?.value);
  const isProtected = PROTECTED.some((p) => pathname === p || pathname.startsWith(`${p}/`));

  if (isProtected && !hasSession) {
    const url = new URL("/login", request.url);
    url.searchParams.set("next", `${pathname}${search}`);
    return withCsp(NextResponse.redirect(url), csp);
  }

  if (isProtected && access && !pathname.startsWith("/account")) {
    const role = roleFromJwt(access);
    const area = `/${pathname.split("/")[1]}`;
    if (role && homeFor(role) !== area && homeFor(role) !== "/login") {
      return withCsp(NextResponse.redirect(new URL(homeFor(role), request.url)), csp);
    }
  }

  return withCsp(NextResponse.next({ request: { headers } }), csp);
}

export const config = {
  matcher: ["/((?!api|_next/static|_next/image|icons|fonts|sw.js|offline.html|manifest.webmanifest|favicon.ico).*)"],
};
