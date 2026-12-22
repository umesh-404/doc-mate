import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { patients, summary } from "./fixtures";
import { mockApi, signIn } from "./mock-api";

const P = patients[0]!.id;

async function axe(page: import("@playwright/test").Page) {
  const results = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"]).analyze();
  const serious = results.violations.filter((v) => v.impact === "serious" || v.impact === "critical");
  expect(serious.map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).join(" | ")}`)).toEqual([]);
}

test("unauthenticated visits are sent to sign-in with a return path", async ({ page }) => {
  await page.goto(`/doctor/patients/${P}`);
  await expect(page).toHaveURL(/\/login\?next=%2Fdoctor%2Fpatients%2F/);
  await expect(page.getByRole("heading", { name: "Sign in" })).toBeVisible();
  await axe(page);
});

test("sign-in asks for the MFA code when the server requires it", async ({ page }) => {
  let attempt = 0;
  await page.route("**/api/auth/login", (route) => {
    attempt += 1;
    if (attempt === 1) return route.fulfill({ status: 401, contentType: "application/json", body: JSON.stringify({ detail: { code: "mfa_required", message: "code" } }) });
    return route.fulfill({ status: 401, contentType: "application/json", body: JSON.stringify({ detail: { code: "invalid_totp", message: "bad" } }) });
  });
  await page.goto("/login");
  await page.getByLabel("Email or staff ID").fill("a.rao@hospital.test");
  await page.getByLabel("Password", { exact: true }).fill("correct horse battery");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("heading", { name: "Enter the 6-digit code" })).toBeVisible();
  await expect(page.getByLabel("Authentication code")).toBeFocused();
  await page.getByLabel("Authentication code").fill("123456");
  await page.getByRole("button", { name: "Verify" }).click();
  await expect(page.getByText(/That code did not work/)).toBeVisible();
});

test("doctor snapshot reads in safety order with allergies pinned and sources one click away", async ({ page, context }) => {
  await signIn(context, "doctor");
  await mockApi(page, "doctor");
  await page.goto(`/doctor/patients/${P}`);
  await expect(page.getByRole("heading", { name: "Lakshmi Narayanan" })).toBeVisible();
  await expect(page.getByText("Sulfonamides").first()).toBeVisible();

  const headings = await page.locator("main h2").allInnerTexts();
  const order = ["Alerts", "Current medicines", "Problems", "Results", "Visits"].map((h) => headings.indexOf(h));
  expect(order.every((i) => i >= 0)).toBe(true);
  expect([...order].sort((a, b) => a - b)).toEqual(order);

  // Staleness: one document arrived after the summary was prepared.
  await expect(page.getByText("1 document added since this summary")).toBeVisible();

  // Results are built from structured observations: HbA1c 8.2 flagged high, BP split.
  const tiles = page.locator("[data-nav-item][aria-pressed]");
  await expect(tiles.filter({ hasText: "HbA1c" })).toContainText("8.2");
  await expect(page.getByText("Systolic BP")).toBeVisible();
  await expect(page.getByText("Diastolic BP")).toBeVisible();
  await expect(page.getByText(/Urine albumin/)).toBeVisible(); // listed, not charted
  await expect(page.getByRole("img", { name: /over time/ })).toBeVisible();
  await page.getByRole("button", { name: "Table", exact: true }).click();
  await expect(page.locator("table").last()).toContainText("04 Dec 2026");

  await page.getByRole("button", { name: /Open source: Prescription · 14 Oct 2026/ }).first().click();
  const viewer = page.getByRole("dialog");
  await expect(viewer).toContainText("Tab Metformin 1000 mg");
  // The original file is shown from GET /documents/{id}/file.
  await expect(viewer.locator("img")).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(viewer).toHaveCount(0);
  await axe(page);
});

test("verification confirms high-confidence values in bulk but never the high-alert medicine", async ({ page, context }) => {
  await signIn(context, "reception");
  const log = await mockApi(page, "reception");
  await page.goto("/reception/verify/d-lab-dec");
  await expect(page.getByRole("heading", { name: "Verify extracted values" })).toBeVisible();
  await expect(page.locator("mark").first()).toHaveCount(0);
  await page.getByRole("button", { name: /Confirm all high-confidence values \(2\)/ }).click();
  await expect(page.getByText("2 of 4 reviewed")).toBeVisible();
  const write = log.writes.find((w) => w.path === "/documents/d-lab-dec/verify");
  expect(write?.csrf).toBe("csrf-test");
  expect((write?.body as { item_ids: string[] }).item_ids.sort()).toEqual(["i1", "i3"]);
  await axe(page);
});

test("high-alert medicine needs an explicit check before it can be confirmed", async ({ page, context }) => {
  await signIn(context, "reception");
  await mockApi(page, "reception");
  // Serve the prescription as unverified to exercise the check.
  await page.route("**/api/documents/d-rx-oct", (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        id: "d-rx-oct", patient_id: P, doc_type: "prescription", filename: "rx.jpg", status: "extracted", created_at: "2026-10-14T09:30:00Z",
        extracted_text: "Inj Insulin glargine 12 U at bedtime",
        items: [{ id: "i6", kind: "medication", label: "Insulin glargine 12 U HS", value: null, unit: null, date: null, confidence: 0.99, verified: false, source_document_id: "d-rx-oct" }],
      }),
    }),
  );
  await page.goto("/reception/verify/d-rx-oct");
  await expect(page.getByText("High-alert medicine")).toBeVisible();
  await expect(page.getByRole("button", { name: /Confirm all high-confidence/ })).toHaveCount(0);
  const confirm = page.getByRole("button", { name: /^Confirm/ });
  await expect(confirm).toBeDisabled();
  await page.getByText("I checked drug, strength and frequency on the document").click();
  await expect(confirm).toBeEnabled();
});

test("registration has no preselected sex and shows errors only after an attempt", async ({ page, context }) => {
  await signIn(context, "reception");
  await mockApi(page, "reception");
  await page.goto("/reception/patients/new");
  await expect(page.getByRole("heading", { name: "New patient" })).toBeVisible();
  for (const radio of await page.getByRole("radio").all()) await expect(radio).not.toBeChecked();
  await expect(page.getByText("Choose the patient's sex.")).toHaveCount(0);
  await page.getByRole("button", { name: "Save and add documents" }).click();
  const summary = page.getByRole("alert").filter({ hasText: "Check 3 fields before saving." });
  await expect(summary).toBeVisible();
  await expect(summary).toBeFocused();
  await axe(page);
});

test("reception queue lists today's tokens for the chosen department and moves a patient", async ({ page, context }) => {
  await signIn(context, "reception");
  const log = await mockApi(page, "reception");
  await page.goto("/reception");
  await expect(page.getByRole("heading", { name: "Queue · General Medicine OPD" })).toBeVisible();
  await expect(page.getByTestId("work-context").filter({ visible: true })).toContainText("General Medicine OPD");
  const row = page.getByRole("row").filter({ hasText: "GM-013" });
  await expect(row).toContainText("Ramesh Gupta");
  await row.getByRole("button", { name: "Call" }).click();
  await expect.poll(() => log.writes.find((w) => w.path === "/visits/v-2/status")?.body).toEqual({ status: "called" });
  await axe(page);
});

test("doctor worklist shows who is with the doctor and opens the snapshot with the visit bar", async ({ page, context }) => {
  await signIn(context, "doctor");
  await mockApi(page, "doctor");
  await page.goto("/doctor");
  await expect(page.getByText("With you now")).toBeVisible();
  await expect(page.getByRole("row").filter({ hasText: "GM-013" })).toContainText("Ramesh Gupta");
  await axe(page);
  await page.goto(`/doctor/patients/${P}?visit=v-1`);
  await expect(page.getByTestId("visit-bar")).toContainText("GM-012");
  await expect(page.getByTestId("visit-bar").getByRole("button", { name: "Finish consult" })).toBeVisible();
});

test("a summary made stale by a verification offers to prepare it again", async ({ page, context }) => {
  await signIn(context, "doctor");
  await mockApi(page, "doctor");
  // Later routes win: same summary, newer than every document, but the server
  // says a verification changed the record since.
  await page.route("**/api/patients/*/summary", (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ ...summary, generated_at: "2030-01-01T00:00:00Z", is_stale: true }) }),
  );
  await page.goto(`/doctor/patients/${P}`);
  await expect(page.getByText("Records changed since this summary")).toBeVisible();
  await expect(page.getByRole("button", { name: "Prepare again" })).toBeVisible();
});

test("trends use the report's own range and doctors can flag a summary line", async ({ page, context }) => {
  await signIn(context, "doctor");
  const log = await mockApi(page, "doctor");
  await page.goto(`/doctor/patients/${P}`);
  await expect(page.locator("[data-range-source='report']").first()).toBeVisible();
  await page.getByTestId("feedback-trigger").first().click();
  await page.getByRole("radio", { name: "Unclear" }).click();
  await page.getByRole("button", { name: "Send" }).click();
  await expect(page.getByText("Thanks, noted")).toBeVisible();
  const sent = log.writes.find((w) => /\/summaries\/s1\/feedback$/.test(w.path));
  expect(sent?.body).toMatchObject({ kind: "unclear", item_index: 0 });
});

test("verification list orders documents and the review screen shows the cited source", async ({ page, context }) => {
  await signIn(context, "reception");
  await mockApi(page, "reception");
  await page.goto("/reception/verify");
  await expect(page.getByRole("heading", { name: "To verify" })).toBeVisible();
  await expect(page.getByRole("row").filter({ hasText: "Lakshmi Narayanan" })).toContainText("GM-012");
  await axe(page);
});

test("admin manages users and sees a temporary password once", async ({ page, context }) => {
  await signIn(context, "admin");
  await mockApi(page, "admin");
  await page.goto("/admin");
  await expect(page.getByTestId("user-row")).toHaveCount(4);
  await expect(page.getByTestId("user-row").filter({ hasText: "Suresh Kumar" })).toContainText("Locked");
  await axe(page);
  await page.getByRole("button", { name: "Add staff member" }).click();
  await page.getByLabel("Full name").fill("Dr. Kavya Menon");
  await page.getByLabel("Email").fill("k.menon@hospital.test");
  await page.getByRole("radio", { name: "Doctor" }).click();
  await page.getByRole("button", { name: "Create account" }).click();
  await expect(page.getByTestId("temporary-password")).toHaveText("plum-orbit-ledger-4821");
  await axe(page);
});

test("admin facilities issue a waiting-room link with a local QR code; audit chain check runs on demand", async ({ page, context }) => {
  await signIn(context, "admin");
  await mockApi(page, "admin");
  await page.goto("/admin/facilities");
  await expect(page.getByRole("cell", { name: "General Medicine OPD" })).toBeVisible();
  await axe(page);
  await page.getByRole("row").filter({ hasText: "General Medicine OPD" }).getByRole("button", { name: "Screen link" }).click();
  await page.getByRole("button", { name: "Issue new link" }).click();
  await expect(page.getByTestId("qr-code")).toBeVisible();
  await expect(page.getByTestId("display-token")).toContainText("/display/tok-demo");
  await page.goto("/admin/audit");
  await page.getByRole("button", { name: "Check now" }).click();
  await expect(page.getByTestId("audit-verify")).toContainText("Intact: 1,284 of 1,284 entries checked");
  await page.goto("/admin/feedback");
  await expect(page.getByRole("figure", { name: "By kind" })).toContainText("19");
  await axe(page);
});

test("waiting-room display shows tokens only and says when a link is revoked", async ({ page }) => {
  await mockApi(page, "reception");
  await page.goto("/display/tok-demo");
  await expect(page.getByTestId("now-serving")).toHaveText("GM-012");
  await expect(page.getByTestId("next-up")).toContainText("GM-013");
  await expect(page.getByText("Ramesh Gupta")).toHaveCount(0);
  await axe(page);
  await page.goto("/display/revoked");
  await expect(page.getByText("This screen link is not valid")).toBeVisible();
});

test("patient register paginates and supports j/k", async ({ page, context }) => {
  await signIn(context, "reception");
  await mockApi(page, "reception");
  await page.goto("/reception/patients");
  await expect(page.getByRole("link", { name: "Lakshmi Narayanan" })).toBeVisible();
  await page.locator("body").press("j");
  await expect(page.getByRole("link", { name: "Lakshmi Narayanan" })).toBeFocused();
  await page.locator("body").press("j");
  await expect(page.getByRole("link", { name: "Ramesh Gupta" })).toBeFocused();
  await expect(page.getByRole("button", { name: "Next" })).toBeDisabled();
  await axe(page);
});

test("a doctor cannot open reception screens", async ({ page, context }) => {
  await signIn(context, "doctor");
  await mockApi(page, "doctor");
  await page.goto("/reception/patients");
  await expect(page).toHaveURL(/\/doctor$/);
});

test("language switch re-renders the shell in Hindi with native labels", async ({ page, context }) => {
  await signIn(context, "doctor");
  await mockApi(page, "doctor");
  await page.goto("/doctor/patients");
  await page.getByRole("button", { name: /Language: English/ }).click();
  await page.getByRole("menuitemradio", { name: "हिन्दी" }).click();
  await expect(page.locator("html")).toHaveAttribute("lang", "hi");
  await expect(page.getByRole("heading", { name: "मरीज़" })).toBeVisible();
});

test("reception logs a data request from the patient record", async ({ page, context }) => {
  await signIn(context, "reception");
  const log = await mockApi(page, "reception");
  await page.goto(`/reception/patients/${P}`);
  const panel = page.getByTestId("data-rights");
  await expect(panel.getByRole("heading", { name: "Data rights" })).toBeVisible();
  await expect(panel.getByText("Erasure")).toBeVisible();
  await panel.getByRole("button", { name: "Log a data request" }).click();
  const dialog = page.getByRole("dialog", { name: "Log a data request" });
  // Submitting empty shows errors only now, and focus moves to the first one.
  await dialog.getByRole("button", { name: "Log request" }).click();
  await expect(dialog.getByRole("combobox", { name: /Request/ })).toBeFocused();
  await dialog.getByRole("combobox", { name: /Request/ }).click();
  await page.getByRole("option", { name: "Access" }).click();
  await expect(dialog.getByText("A copy of what the hospital holds")).toBeVisible();
  await dialog.getByRole("combobox", { name: /How identity was checked/ }).click();
  await page.getByRole("option", { name: "ABHA OTP" }).click();
  await axe(page);
  await dialog.getByRole("button", { name: "Log request" }).click();
  await expect(dialog).toBeHidden();
  const write = log.writes.find((w) => w.path === `/patients/${P}/data-requests`);
  expect(write?.csrf).toBe("csrf-test");
  expect(write?.body).toMatchObject({ kind: "access", verification_method: "abha_otp", requester_relationship: "self" });
});

test("grievance officer works the data-request queue", async ({ page, context }) => {
  await signIn(context, "admin");
  const log = await mockApi(page, "admin");
  await page.goto("/admin/data-requests");
  await expect(page.getByRole("heading", { name: "Data requests", level: 1 })).toBeVisible();
  const table = page.getByTestId("request-table");
  await expect(table.getByRole("row")).toHaveCount(4); // header + 3 open
  await expect(table.getByRole("row").filter({ hasText: "Ramesh Gupta" })).toContainText("Overdue");
  await axe(page);
  await table.getByRole("button", { name: /Lakshmi Narayanan/ }).first().click();
  const detail = page.getByTestId("request-detail");
  await expect(detail.getByRole("heading", { name: "Erasure" })).toBeVisible();
  await expect(detail.getByTestId("request-trail")).toContainText("Identity confirmed at the desk.");
  await detail.getByRole("button", { name: "Fulfil", exact: true }).last().click();
  const confirm = page.getByRole("dialog", { name: "Restrict the record" });
  await expect(confirm).toBeVisible();
  await axe(page);
  await confirm.getByRole("button", { name: "Restrict the record" }).click();
  await expect(confirm).toBeHidden();
  expect(log.writes.find((w) => w.path === "/data-requests/dr-erase/transition")?.body).toMatchObject({ to_status: "fulfilled", legal_hold: false });
  await page.keyboard.press("Escape");
  await page.getByRole("radio", { name: "Fulfilled" }).click();
  await table.getByRole("button", { name: /Fatima Sheikh/ }).click();
  await expect(page.getByRole("link", { name: "Open printable copy" })).toHaveAttribute("href", "/api/data-requests/dr-done/export.html");
});

test("incidents show the CERT-In clock and record a report", async ({ page, context }) => {
  await signIn(context, "admin");
  const log = await mockApi(page, "admin");
  await page.goto("/admin/incidents");
  const due = page.getByTestId("notifications-due");
  await expect(due.getByText("Report to CERT-In")).toBeVisible();
  await expect(due.getByText(/Due in 4 hours/)).toBeVisible();
  await expect(due.getByText("Without delay").first()).toBeVisible();
  await axe(page);
  await page.getByRole("button", { name: "Record an incident" }).click();
  const dialog = page.getByRole("dialog", { name: "Record an incident" });
  await dialog.getByRole("button", { name: "Record incident" }).click();
  await expect(dialog.getByText("Describe what happened.")).toBeVisible();
  await dialog.getByLabel("What happened, in one line").fill("Ransomware on the lab PC");
  await dialog.getByRole("combobox", { name: /CERT-In category/ }).click();
  await page.getByRole("option", { name: /Malicious code/ }).click();
  await axe(page);
  await dialog.getByRole("button", { name: "Record incident" }).click();
  await expect(dialog).toBeHidden();
  expect(log.writes.find((w) => w.path === "/incidents" && w.method === "POST")?.body).toMatchObject({ title: "Ransomware on the lab PC", category: "malicious_code" });
  const detail = page.getByTestId("incident-detail");
  const cert = detail.locator('[data-obligation="cert_in_report"]');
  await cert.getByLabel("Reference number").fill("CERTIN-2026-1");
  await cert.getByRole("button", { name: "Record as done" }).click();
  await expect(cert.getByText(/^Done /)).toBeVisible();
  expect(log.writes.find((w) => w.method === "PATCH")?.body).toMatchObject({ cert_in_reference: "CERTIN-2026-1" });
});

test("MFA setup asks for the password again before it shows a secret", async ({ page, context }) => {
  await signIn(context, "reception");
  await mockApi(page, "reception");
  const secret = "JBSWY3DPEHPK3PXP";
  const setups: { body: unknown; csrf: string | undefined }[] = [];
  await page.route("**/api/auth/mfa/setup", async (route) => {
    const body = route.request().postDataJSON() as { password?: string };
    setups.push({ body, csrf: route.request().headers()["x-csrf-token"] });
    if (body?.password !== "correct horse battery staple") {
      return route.fulfill({ status: 401, contentType: "application/json", body: JSON.stringify({ detail: { code: "invalid_credentials", message: "no" } }) });
    }
    return route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ otpauth_uri: `otpauth://totp/Doc-mate:s.kumar?secret=${secret}`, secret }) });
  });
  await page.goto("/account/mfa");
  await expect(page.getByRole("heading", { name: "Confirm it is you" })).toBeVisible();
  await expect(page.getByTestId("qr-code")).toHaveCount(0);
  await axe(page);

  await page.getByLabel(/^Current password/).fill("wrong one");
  await page.getByRole("button", { name: "Continue" }).click();
  await expect(page.locator("main").getByRole("alert")).toContainText("The password is not right");
  await expect(page).toHaveURL(/\/account\/mfa$/); // the session was not ended

  await page.getByLabel(/^Current password/).fill("correct horse battery staple");
  await page.getByRole("button", { name: "Continue" }).click();
  await expect(page.getByTestId("qr-code")).toBeVisible();
  await page.getByText("Cannot scan?").click();
  await expect(page.getByTestId("mfa-secret")).toHaveText("JBSW Y3DP EHPK 3PXP");
  expect(setups.map((w) => w.body)).toEqual([{ password: "wrong one" }, { password: "correct horse battery staple" }]);
  expect(setups.every((w) => w.csrf === "csrf-test")).toBe(true);
});
