import { expect, test, type Page } from "@playwright/test";
import { patients } from "./fixtures";
import { mockApi, signIn } from "./mock-api";

/*
 * The production build's Content-Security-Policy (lib/csp.ts, set by
 * proxy.ts): pages must work with nonce-only scripts, and nothing on them may
 * trip the policy.
 */

const P = patients[0]!.id;
// A one-page PDF, so the source viewer takes its <object data="blob:..."> path.
const PDF = Buffer.from(
  "%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n" +
    "3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 200 200]>>endobj\ntrailer<</Root 1 0 R>>\n%%EOF\n",
);

async function watchCsp(page: Page): Promise<string[]> {
  const seen: string[] = [];
  page.on("console", (msg) => {
    if (/Content Security Policy|Refused to/i.test(msg.text())) seen.push(`console: ${msg.text()}`);
  });
  await page.exposeFunction("__cspViolation", (v: string) => seen.push(`event: ${v}`));
  await page.addInitScript(() => {
    document.addEventListener("securitypolicyviolation", (e) => {
      (window as unknown as { __cspViolation: (v: string) => void }).__cspViolation(
        `${e.effectiveDirective} blocked ${e.blockedURI || "inline"} (${e.sourceFile}:${e.lineNumber})`,
      );
    });
  });
  return seen;
}

function scriptSrc(csp: string | undefined): string {
  return (csp ?? "").split(";").map((d) => d.trim()).find((d) => d.startsWith("script-src")) ?? "";
}

test("each page response carries its own nonce and no inline-script allowance", async ({ request }) => {
  const nonces = new Set<string>();
  for (let i = 0; i < 3; i += 1) {
    const res = await request.get("/login");
    expect(res.status()).toBe(200);
    const csp = res.headers()["content-security-policy"];
    const src = scriptSrc(csp);
    expect(src).not.toContain("'unsafe-inline'");
    expect(src).not.toContain("'unsafe-eval'");
    expect(src).toContain("'strict-dynamic'");
    const nonce = /'nonce-([^']+)'/.exec(src)?.[1];
    expect(nonce).toBeTruthy();
    // Next put the same nonce on the scripts it rendered.
    const html = await res.text();
    const scripts = html.match(/<script\b[^>]*>/g) ?? [];
    expect(scripts.length).toBeGreaterThan(0);
    for (const tag of scripts) expect(tag).toContain(`nonce="${nonce}"`);
    nonces.add(nonce!);
  }
  expect(nonces.size).toBe(3);
});

test("sign-in renders and runs its client code with no CSP violation", async ({ page }) => {
  const seen = await watchCsp(page);
  await page.route("**/api/auth/login", (route) =>
    route.fulfill({ status: 401, contentType: "application/json", body: JSON.stringify({ detail: { code: "mfa_required", message: "code" } }) }),
  );
  await page.goto("/login");
  await expect(page.getByRole("heading", { name: "Sign in" })).toBeVisible();
  await page.getByLabel("Email or staff ID").fill("a.rao@hospital.test");
  await page.getByLabel("Password", { exact: true }).fill("correct horse battery");
  await page.getByRole("button", { name: "Sign in" }).click();
  // The code step only appears if the hydrated client handled the 401.
  await expect(page.getByRole("heading", { name: "Enter the 6-digit code" })).toBeVisible();
  expect(seen).toEqual([]);
});

test("doctor snapshot, charts and the PDF source viewer run with no CSP violation", async ({ page, context }) => {
  const seen = await watchCsp(page);
  await signIn(context, "doctor", "en", "dark");
  await mockApi(page, "doctor");
  await page.route(/\/api\/documents\/[^/]+\/file$/, (route) =>
    route.fulfill({ status: 200, contentType: "application/pdf", body: PDF }),
  );
  // Headless Chromium has no PDF viewer, so the app would show its fallback
  // text; claim one so the <object data="blob:..."> path (object-src) runs.
  await page.addInitScript(() => Object.defineProperty(Navigator.prototype, "pdfViewerEnabled", { get: () => true }));
  await page.goto(`/doctor/patients/${P}`);
  // Theme from the cookie is on <html> in the server HTML: no script, no flash.
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  await expect(page.getByRole("heading", { name: "Lakshmi Narayanan" })).toBeVisible();
  await expect(page.getByRole("img", { name: /over time/ })).toBeVisible();
  await page.getByRole("button", { name: /Open source: Prescription · 14 Oct 2026/ }).first().click();
  const viewer = page.getByRole("dialog");
  const object = viewer.locator('object[type="application/pdf"]');
  await expect(object).toHaveCount(1);
  expect(await object.getAttribute("data")).toMatch(/^blob:/);
  // Client navigation loads more route chunks under 'strict-dynamic'.
  await page.keyboard.press("Escape");
  await page.goto("/doctor");
  await expect(page.locator("main")).toBeVisible();
  expect(seen).toEqual([]);
});

test("waiting-room display runs with no CSP violation", async ({ page }) => {
  const seen = await watchCsp(page);
  await mockApi(page, "reception");
  await page.goto("/display/tok-demo");
  await expect(page.getByText("Now serving")).toBeVisible();
  expect(seen).toEqual([]);
});

test("the service worker still registers and controls the page", async ({ page, context }) => {
  const seen = await watchCsp(page);
  await signIn(context, "reception");
  await mockApi(page, "reception");
  await page.goto("/reception");
  const scope = await page.evaluate(async () => (await navigator.serviceWorker.ready).scope);
  expect(scope).toMatch(/\/$/);
  expect(seen).toEqual([]);
});
