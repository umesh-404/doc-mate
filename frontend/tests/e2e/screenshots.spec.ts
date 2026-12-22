import { mkdirSync } from "node:fs";
import { join } from "node:path";
import { test } from "@playwright/test";
import { patients } from "./fixtures";
import { mockApi, signIn, type Role } from "./mock-api";

/**
 * Visual review captures. Run with SHOTS_DIR=/path npx playwright test screenshots.
 * Skipped otherwise.
 */
const dir = process.env.SHOTS_DIR;
test.skip(!dir, "set SHOTS_DIR to capture screenshots");

const P = patients[0]!.id;
const screens: { name: string; role: Role; path: string }[] = [
  { name: "snapshot", role: "doctor", path: `/doctor/patients/${P}` },
  { name: "verify", role: "reception", path: "/reception/verify/d-lab-dec" },
  { name: "register", role: "reception", path: "/reception/patients/new" },
  { name: "patients", role: "reception", path: "/reception/patients" },
  { name: "record", role: "reception", path: `/reception/patients/${P}` },
  { name: "queue", role: "doctor", path: "/doctor" },
  { name: "audit", role: "admin", path: "/admin/audit" },
  { name: "data-requests", role: "admin", path: "/admin/data-requests" },
  { name: "incidents", role: "admin", path: "/admin/incidents" },
];
const viewports = [
  { tag: "desktop", width: 1440, height: 900 },
  { tag: "mobile", width: 390, height: 844 },
];

for (const vp of viewports) {
  for (const theme of ["light", "dark"] as const) {
    for (const s of screens) {
      test(`${s.name} ${vp.tag} ${theme}`, async ({ browser }) => {
        const context = await browser.newContext({ viewport: { width: vp.width, height: vp.height }, deviceScaleFactor: 1, colorScheme: theme, hasTouch: vp.tag === "mobile" });
        await signIn(context, s.role, "en", theme);
        const page = await context.newPage();
        await mockApi(page, s.role);
        await page.goto(s.path);
        await page.waitForLoadState("networkidle");
        await page.waitForTimeout(400);
        mkdirSync(dir!, { recursive: true });
        await page.screenshot({ path: join(dir!, `${s.name}-${vp.tag}-${theme}.png`), fullPage: true });
        await context.close();
      });
    }
  }
}

for (const locale of ["hi", "te", "ta"] as const) {
  for (const s of [screens[0]!, screens[2]!]) {
    test(`${s.name} desktop ${locale}`, async ({ browser }) => {
      const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
      await signIn(context, s.role, locale, "light");
      const page = await context.newPage();
      await mockApi(page, s.role);
      await page.goto(s.path);
      await page.waitForLoadState("networkidle");
      await page.waitForTimeout(400);
      mkdirSync(dir!, { recursive: true });
      await page.screenshot({ path: join(dir!, `${s.name}-desktop-${locale}.png`), fullPage: true });
      await context.close();
    });
  }
}

test("login desktop light", async ({ browser }) => {
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  const page = await context.newPage();
  await page.goto("/login");
  mkdirSync(dir!, { recursive: true });
  await page.screenshot({ path: join(dir!, "login-desktop-light.png") });
  await context.close();
});
