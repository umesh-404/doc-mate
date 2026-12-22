import { NextResponse, type NextRequest } from "next/server";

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

export function proxy(request: NextRequest) {
  const { pathname, search } = request.nextUrl;

  if (pathname.startsWith("/design-system") && process.env.NODE_ENV === "production") {
    return NextResponse.rewrite(new URL("/not-found-page", request.url));
  }

  const access = request.cookies.get("dm_access")?.value;
  const hasSession = Boolean(access || request.cookies.get("dm_csrf")?.value);
  const isProtected = PROTECTED.some((p) => pathname === p || pathname.startsWith(`${p}/`));

  if (isProtected && !hasSession) {
    const url = new URL("/login", request.url);
    url.searchParams.set("next", `${pathname}${search}`);
    return NextResponse.redirect(url);
  }

  if (isProtected && access && !pathname.startsWith("/account")) {
    const role = roleFromJwt(access);
    const area = `/${pathname.split("/")[1]}`;
    if (role && homeFor(role) !== area && homeFor(role) !== "/login") {
      return NextResponse.redirect(new URL(homeFor(role), request.url));
    }
  }

  const headers = new Headers(request.headers);
  headers.set("x-dm-path", `${pathname}${search}`);
  return NextResponse.next({ request: { headers } });
}

export const config = {
  matcher: ["/((?!api|_next/static|_next/image|icons|fonts|sw.js|offline.html|manifest.webmanifest|favicon.ico).*)"],
};
