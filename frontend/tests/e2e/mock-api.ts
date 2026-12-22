import type { BrowserContext, Page, Route } from "@playwright/test";
import * as fx from "./fixtures";

export type Role = keyof typeof fx.users;

function b64url(obj: unknown): string {
  return Buffer.from(JSON.stringify(obj)).toString("base64url");
}

/** Session cookies as the backend sets them (the JWT is unsigned test data). */
export async function signIn(context: BrowserContext, role: Role, locale = "en", theme?: "light" | "dark") {
  const base = { domain: "127.0.0.1", path: "/", sameSite: "Lax" as const };
  const jwt = `${b64url({ alg: "none" })}.${b64url({ sub: fx.users[role].id, role })}.x`;
  await context.addCookies([
    { ...base, name: "dm_access", value: jwt, httpOnly: true },
    { ...base, name: "dm_csrf", value: "csrf-test" },
    { ...base, name: "dm_locale", value: locale },
    ...(theme ? [{ ...base, name: "dm_theme", value: theme }] : []),
  ]);
}

const json = (route: Route, status: number, body: unknown) =>
  route.fulfill({ status, contentType: "application/json", body: JSON.stringify(body) });

export interface MockLog {
  writes: { method: string; path: string; csrf: string | null; body: unknown }[];
}

/** Mocks /api/* at the network layer. Platform endpoints answer 404 like today's backend. */
export async function mockApi(page: Page, role: Role): Promise<MockLog> {
  const log: MockLog = { writes: [] };
  await page.route("**/api/**", async (route) => {
    const req = route.request();
    const url = new URL(req.url());
    const path = url.pathname.replace(/^\/api/, "");
    const method = req.method();
    if (method !== "GET") {
      let body: unknown = null;
      try {
        body = req.postDataJSON();
      } catch {
        body = req.postData();
      }
      log.writes.push({ method, path, csrf: req.headers()["x-csrf-token"] ?? null, body });
    }

    if (path === "/auth/me") return json(route, 200, fx.users[role]);
    if (path === "/auth/login") return json(route, 200, { user: fx.users[role] });
    if (path === "/auth/logout" || path === "/auth/refresh") return json(route, 200, {});
    if (path === "/patients" && method === "GET") return json(route, 200, fx.patients);
    if (path === "/patients" && method === "POST") return json(route, 201, { ...fx.patients[3], id: "new-patient", ...(req.postDataJSON() as object) });
    const pm = /^\/patients\/([^/]+)$/.exec(path);
    if (pm) {
      const p = fx.patients.find((x) => x.id === pm[1]);
      return p ? json(route, 200, p) : json(route, 404, { detail: "Patient not found" });
    }
    if (/^\/patients\/[^/]+\/summary$/.test(path)) return json(route, 200, fx.summary);
    if (/^\/patients\/[^/]+\/interactions$/.test(path)) return json(route, 200, fx.interactions);
    if (path === "/documents" && method === "GET") {
      return json(route, 200, url.searchParams.get("patient_id") === fx.patients[0]!.id ? fx.documents : []);
    }
    const dm = /^\/documents\/([^/]+)$/.exec(path);
    if (dm) {
      const d = fx.documents.find((x) => x.id === dm[1]);
      if (!d) return json(route, 404, { detail: "Document not found" });
      return json(route, 200, { ...d, extracted_text: fx.extractedText[d.id], items: fx.items[d.id] ?? [] });
    }
    const vm = /^\/documents\/([^/]+)\/verify$/.exec(path);
    if (vm) {
      const d = fx.documents.find((x) => x.id === vm[1])!;
      const ids = (req.postDataJSON() as { item_ids: string[] }).item_ids;
      return json(route, 200, {
        ...d,
        extracted_text: fx.extractedText[d.id],
        items: (fx.items[d.id] as { id: string }[]).map((i) => (ids.includes(i.id) ? { ...i, verified: true } : i)),
      });
    }
    if (path.startsWith("/audit/recent")) return json(route, 200, fx.audit);
    // Not implemented on the backend yet (queue, visits, admin users, document file, item edits).
    return json(route, 404, { detail: "Not Found" });
  });
  return log;
}
