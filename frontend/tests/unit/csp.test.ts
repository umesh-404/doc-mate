// @vitest-environment node
import { NextRequest } from "next/server";
import { describe, expect, it } from "vitest";
import { buildCsp, newNonce } from "@/lib/csp";
import { proxy } from "@/proxy";

const directives = (csp: string) => new Map(csp.split(";").map((d) => d.trim().split(/\s+/)).map(([k, ...v]) => [k!, v]));

describe("content security policy", () => {
  it("allows scripts only by nonce, never inline or eval in production", () => {
    const d = directives(buildCsp("abc123=="));
    expect(d.get("script-src")).toEqual(["'self'", "'nonce-abc123=='", "'strict-dynamic'"]);
    expect(d.get("object-src")).toEqual(["blob:"]); // PDF viewer
    expect(d.get("worker-src")).toEqual(["'self'"]); // service worker
    expect(d.get("frame-ancestors")).toEqual(["'none'"]);
  });

  it("adds unsafe-eval only for next dev", () => {
    expect(directives(buildCsp("n", { dev: true })).get("script-src")).toContain("'unsafe-eval'");
  });

  it("makes a fresh 128-bit nonce in the alphabet Next parses", () => {
    const a = newNonce();
    expect(a).toMatch(/^[A-Za-z0-9+/]{22}==$/);
    expect(new Set(Array.from({ length: 50 }, newNonce)).size).toBe(50);
  });

  it("sets the same nonce on the request (for Next) and the response, on every path", () => {
    for (const path of ["/login", "/display/abc", "/doctor/patients/x", "/reception"]) {
      const res = proxy(new NextRequest(`http://localhost${path}`, { headers: { cookie: "dm_access=a.b.c" } }));
      const csp = res.headers.get("content-security-policy");
      expect(csp, path).toMatch(/'nonce-[A-Za-z0-9+/]+=*'/);
      // NextResponse.next({ request: { headers } }) forwards request headers
      // to the renderer as x-middleware-request-*; Next reads the nonce there.
      expect(res.headers.get("x-middleware-request-content-security-policy"), path).toBe(csp);
      expect(csp).toContain(`'nonce-${res.headers.get("x-middleware-request-x-nonce")}'`);
    }
    // A redirect to sign-in carries the policy as well.
    const redirect = proxy(new NextRequest("http://localhost/doctor"));
    expect(redirect.status).toBe(307);
    expect(redirect.headers.get("content-security-policy")).toContain("'strict-dynamic'");
  });
});
