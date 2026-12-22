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

/** A 1×1 grey PNG, enough for the file viewer to show an image. */
const PNG = Buffer.from(
  "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAAAAAA6fptVAAAACklEQVR4nGO4BwAA2wDXAJ8Q5gAAAABJRU5ErkJggg==",
  "base64",
);

/** Mocks /api/* at the network layer with the platform API's shapes. */
const P0 = fx.patients[0]!.id;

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
    if (path === "/patients" && method === "GET") {
      const q = (url.searchParams.get("q") ?? "").toLowerCase();
      const rows = q ? fx.patients.filter((p) => p.full_name.toLowerCase().includes(q)) : fx.patients;
      return route.fulfill({ status: 200, contentType: "application/json", headers: { "X-Total-Count": String(rows.length) }, body: JSON.stringify(rows) });
    }
    if (path === "/patients/duplicate-check") return json(route, 200, { candidates: [], abha_registered_elsewhere: false });
    if (/^\/patients\/[^/]+\/observations$/.test(path)) return json(route, 200, fx.observations);
    const pdr = /^\/patients\/([^/]+)\/data-requests$/.exec(path);
    if (pdr) {
      if (method === "GET") return json(route, 200, fx.dataRequests.filter((r) => r.patient_id === pdr[1]));
      const b = req.postDataJSON() as Record<string, unknown>;
      return json(route, 201, { ...fx.dataRequests[2], id: "dr-new", ...b, status: "received" });
    }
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
    if (/^\/documents\/[^/]+\/file$/.test(path)) return route.fulfill({ status: 200, contentType: "image/png", body: PNG });
    const pr = /^\/documents\/([^/]+)\/processing$/.exec(path);
    if (pr) {
      const d = fx.documents.find((x) => x.id === pr[1]);
      return json(route, 200, { document_id: pr[1], patient_id: d?.patient_id, status: d?.status ?? "extracted", attempts: 1, last_job_id: 1, error: null, processing_started_at: null, processed_at: "2026-12-05T08:01:00Z", updated_at: "2026-12-05T08:01:00Z" });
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
    if (path === "/admin/audit/verify") return json(route, 200, { ok: true, checked: 1284, total_rows: 1284, first_bad_seq: null, problem: null });

    // Platform: facilities, departments, assignments, visits.
    if (path === "/facilities") return json(route, 200, [fx.facility]);
    if (/^\/facilities\/[^/]+\/departments$/.test(path)) return json(route, 200, fx.departments);
    if (path === "/staff-assignments" && method === "GET") {
      const uid = url.searchParams.get("user_id") ?? fx.users[role].id;
      return json(route, 200, role === "admin" && !url.searchParams.get("user_id") ? fx.assignments : fx.assignments.filter((a) => a.user_id === uid));
    }
    if (/^\/departments\/[^/]+\/queue$/.test(path)) return json(route, 200, fx.queuePage);
    if (path === "/visits/worklist") return json(route, 200, fx.worklist.filter((v) => v.status !== "done"));
    const vg = /^\/visits\/([^/]+)$/.exec(path);
    if (vg) return json(route, 200, fx.visits.find((v) => v.id === vg[1]) ?? fx.visits[0]);
    const vs = /^\/visits\/([^/]+)\/status$/.exec(path);
    if (vs) return json(route, 200, { ...fx.visits.find((v) => v.id === vs[1])!, status: (req.postDataJSON() as { status: string }).status });
    if (path === "/visits" && method === "POST") return json(route, 201, { ...fx.visits[1]!, id: "v-new", token_number: 15, token_label: "GM-015", status: "waiting" });
    if (path === "/jobs/documents") return json(route, 200, { total: url.searchParams.get("status") === "extracted" ? 1 : 0, items: url.searchParams.get("status") === "extracted" ? [{ document_id: "d-lab-dec", patient_id: P0, status: "extracted", attempts: 1, last_job_id: 1, error: null, processing_started_at: null, processed_at: "2026-12-22T04:00:00Z", updated_at: "2026-12-22T04:00:00Z" }] : [] });

    // Review actions on single items.
    const it = /^\/clinical-items\/([^/]+)(\/reject|\/reset)?$/.exec(path);
    if (it) {
      const all = Object.values(fx.items).flat() as { id: string }[];
      const item = all.find((x) => x.id === it[1]) ?? { id: it[1] };
      const status = it[2] === "/reject" ? "rejected" : it[2] === "/reset" ? "pending" : "edited";
      return json(route, 200, { ...item, ...(method === "PATCH" ? (req.postDataJSON() as object) : {}), review_status: status, verified: status === "edited" });
    }

    // Summary feedback.
    if (/^\/summaries\/[^/]+\/feedback$/.test(path)) return json(route, 201, { id: "fb-new", created_at: "2026-12-22T05:00:00Z" });

    // Admin.
    if (path === "/admin/users" && method === "GET") return json(route, 200, fx.adminUsers);
    if (path === "/admin/users" && method === "POST") {
      const b = req.postDataJSON() as { email: string; full_name: string; role: string };
      return json(route, 201, { user: { ...fx.adminUsers[1]!, id: "u-new", ...b, must_change_password: true, mfa_enabled: false, last_login_at: null }, temporary_password: "plum-orbit-ledger-4821" });
    }
    if (path === "/admin/feedback") return json(route, 200, fx.feedbackStats);

    // Data-principal requests and incidents.
    if (path === "/data-requests") {
      const status = url.searchParams.get("status");
      const overdue = url.searchParams.get("overdue") === "true";
      const items = fx.dataRequests.filter((r) => (!status || r.status === status) && (!overdue || r.overdue));
      return json(route, 200, { total: items.length, items });
    }
    const drq = /^\/data-requests\/([^/]+)(\/transition|\/notes|\/export\.html|\/export)?$/.exec(path);
    if (drq) {
      const r = fx.dataRequests.find((x) => x.id === drq[1]);
      if (!r) return json(route, 404, { detail: { code: "not_found", message: "Not found" } });
      const detail = { ...r, events: fx.requestEvents[r.id] ?? [{ at: r.received_at, actor_role: "reception", event: "created", to_status: "received", note: null }] };
      if (drq[2] === "/transition") {
        const b = req.postDataJSON() as { to_status: string };
        return json(route, 200, { request: { ...r, status: b.to_status, retention_until: r.kind === "erasure" ? "2029-12-22" : null, patient_restricted: r.kind === "erasure" }, result: {} });
      }
      if (drq[2] === "/notes") return json(route, 200, detail);
      if (drq[2] === "/export.html") return route.fulfill({ status: 200, contentType: "text/html", body: "<!doctype html><html lang=en><title>Copy</title><h1>Your health record</h1></html>" });
      if (drq[2] === "/export") return json(route, 200, { summary: { name: r.patient_name } });
      return json(route, 200, detail);
    }
    if (path === "/incidents/meta") return json(route, 200, fx.incidentMeta);
    if (path === "/incidents/notifications-due") return json(route, 200, fx.notificationsDue);
    if (path === "/incidents" && method === "GET") return json(route, 200, fx.incidents);
    if (path === "/incidents" && method === "POST") {
      const b = req.postDataJSON() as Record<string, unknown>;
      return json(route, 201, { ...fx.incidents[0], id: "inc-new", ...b });
    }
    const inc = /^\/incidents\/([^/]+)$/.exec(path);
    if (inc) {
      const i = fx.incidents.find((x) => x.id === inc[1]) ?? { ...fx.incidents[0], id: inc[1] };
      const events = [{ at: i.detected_at, event: "created", note: null }];
      if (method === "PATCH") {
        const b = req.postDataJSON() as Record<string, unknown>;
        const obligations = (i.obligations as { obligation: string }[]).map((o) =>
          o.obligation === "cert_in_report" && b.cert_in_reported_at ? { ...o, done: true, done_at: b.cert_in_reported_at } : o,
        );
        return json(route, 200, { ...i, ...b, obligations, events: [...events, { at: new Date().toISOString(), event: "cert_in_reported_at", note: null }] });
      }
      return json(route, 200, { ...i, events });
    }
    if (/^\/departments\/[^/]+\/display-tokens$/.test(path)) {
      if (method === "GET") return json(route, 200, [{ id: "dt-0", department_id: "dep-gen", label: "Hall A TV", created_at: "2026-12-01T00:00:00Z", expires_at: "2026-12-31T00:00:00Z", revoked_at: null, active: true }]);
      return json(route, 201, { id: "dt-1", token: "tok-demo", url_path: "/display/tok-demo", expires_at: "2027-06-22T00:00:00Z", label: null });
    }
    if (/^\/display-tokens\/[^/]+$/.test(path)) return route.fulfill({ status: 204 });

    // Public waiting-room display.
    const dsp = /^\/display\/([^/]+)$/.exec(path);
    if (dsp) return dsp[1] === "revoked" ? json(route, 404, { detail: { code: "display_token_invalid", message: "gone" } }) : json(route, 200, fx.displayBoard);

    return json(route, 404, { detail: "Not Found" });
  });
  return log;
}
