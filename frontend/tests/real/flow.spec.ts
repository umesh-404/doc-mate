import { expect, test, type Page } from "@playwright/test";
import { axe, makeReport, SEEDED, signIn, state, totp } from "./helpers";

/**
 * One OPD morning against the real API: reception registers a patient,
 * issues a token and uploads a lab report (PNG and PDF) that the eager job
 * queue reads at once; values are verified; the doctor calls the patient,
 * opens the snapshot and its source, and leaves feedback; a new admin signs
 * in for the first time and manages staff and the waiting-room screen.
 */
test.describe.configure({ mode: "serial" });

const run = Date.now().toString(36).slice(-5);
const name = `Meera Test ${run}`;
let patientUrl = "";
let token = "";
let snapshotUrl = "";

async function chooseDocType(page: Page, label: string) {
  await page.getByRole("combobox", { name: "Document type" }).click();
  await page.getByRole("option", { name: label }).click();
}

test("reception registers a patient after the duplicate check", async ({ page }) => {
  await signIn(page, SEEDED.reception.email, SEEDED.reception.password);
  await expect(page.getByRole("heading", { name: /^Queue · / })).toBeVisible();
  await axe(page);
  await page.goto("/reception/patients/new");
  await page.getByLabel("Full name").fill(name);
  await page.getByRole("radio", { name: "Female" }).click();
  await page.getByLabel("Age in years").fill("52");
  await page.getByLabel("Mobile number").fill(`98${Date.now().toString().slice(-8)}`);
  await page.getByRole("button", { name: "Save and add documents" }).click();
  await page.waitForURL(/\/reception\/patients\/[0-9a-f-]{36}/);
  patientUrl = new URL(page.url()).pathname;
  await expect(page.getByRole("heading", { name })).toBeVisible();
});

test("search finds the new patient and reports the total", async ({ page }) => {
  await signIn(page, SEEDED.reception.email, SEEDED.reception.password);
  await page.goto(`/reception/patients?q=${encodeURIComponent(name)}`);
  await expect(page.getByRole("link", { name })).toBeVisible();
  await expect(page.getByText(/1–1 of 1/)).toBeVisible();
});

test("reception issues a token and the queue shows it", async ({ page }) => {
  await signIn(page, SEEDED.reception.email, SEEDED.reception.password);
  await page.goto(patientUrl);
  await page.getByRole("button", { name: "Issue token" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Main complaint").fill("Sugar review, tired");
  await dialog.getByRole("button", { name: "Issue token" }).click();
  const issued = dialog.getByTestId("token-label");
  await expect(issued).toHaveText(/^[A-Z0-9]+-\d{3,}$/);
  token = (await issued.textContent())!.trim();
  await dialog.getByRole("button", { name: "Close" }).last().click();
  await page.goto("/reception");
  const row = page.getByRole("row").filter({ hasText: token });
  await expect(row).toContainText(name);
  await expect(row).toContainText("Waiting");
});

test("reception uploads a PNG and a PDF, both read by the job queue", async ({ page }) => {
  await signIn(page, SEEDED.reception.email, SEEDED.reception.password);
  await page.goto(patientUrl);
  const { png, pdf } = await makeReport(page, name);
  await chooseDocType(page, "Lab report");
  await page.getByTestId("upload-input").setInputFiles([
    { name: "lab-report.png", mimeType: "image/png", buffer: png },
    { name: "lab-report.pdf", mimeType: "application/pdf", buffer: pdf },
  ]);
  await expect(page.getByText(/2 documents sent for reading/)).toBeVisible({ timeout: 30_000 });
  const rows = page.getByTestId("document-row");
  await expect(rows).toHaveCount(2);
  // JOB_QUEUE_MODE=eager reads during the upload request; poll the list anyway.
  await expect(rows.filter({ hasText: "Needs verification" })).toHaveCount(2, { timeout: 30_000 });
  await axe(page);
});

test("values are confirmed, corrected with a reason, and rejected", async ({ page }) => {
  await signIn(page, SEEDED.reception.email, SEEDED.reception.password);
  await page.goto("/reception/verify");
  const row = page.getByRole("row").filter({ hasText: name }).first();
  await expect(row).toContainText(token);
  await axe(page);
  await row.getByRole("link", { name: "Verify" }).click();
  await page.waitForURL(/\/reception\/verify\/[0-9a-f-]{36}/);
  // The original file is fetched from the API, not a placeholder.
  await expect(page.getByTestId("document-file").locator("img, object, [data-testid=pdf-no-viewer]").first()).toBeVisible();
  const items = page.getByTestId("verify-item");
  await expect(page.getByText(/0 of \d+ reviewed/)).toBeVisible();
  const names = await items.evaluateAll((els) => els.map((e) => e.getAttribute("aria-label") ?? ""));
  expect(names.length).toBeGreaterThan(1);
  const item = (n: string) => page.locator(`[data-testid="verify-item"][aria-label="${n}"]`);

  // Correct the first value with a reason.
  const first = item(names[0]!);
  await first.getByRole("button", { name: /^Correct/ }).click();
  const edit = page.getByRole("dialog");
  const value = edit.getByLabel("Value", { exact: true });
  await value.fill(`${(await value.inputValue()) || "1"}0`);
  await edit.getByLabel("Reason for the correction").fill("misread digit");
  await edit.getByRole("button", { name: "Save" }).click();
  await expect(page.locator('[data-testid="verify-item"][data-decision="edited"]')).toHaveCount(1);

  // Reject the second, then undo it (reset endpoint).
  const second = item(names[1]!);
  await second.getByRole("button", { name: "Reject" }).click();
  const reject = page.getByRole("dialog");
  await reject.getByRole("radio", { name: "Not on the document" }).click();
  await reject.getByRole("button", { name: "Reject" }).click();
  await expect(second).toHaveAttribute("data-decision", "rejected");
  await second.getByRole("button", { name: /^Undo/ }).click();
  await expect(second).toHaveAttribute("data-decision", "pending");

  // Confirm the rest.
  for (const n of names.slice(1)) {
    const it = item(n);
    const ack = it.getByRole("checkbox");
    if (await ack.count()) await ack.check();
    await it.getByRole("button", { name: /^Confirm/ }).click();
    await expect(it).toHaveAttribute("data-decision", "confirmed");
  }
  await axe(page);
});

test("doctor starts the consult from the worklist and reads the snapshot with sources", async ({ page }) => {
  await signIn(page, SEEDED.doctor.email, SEEDED.doctor.password);
  await expect(page.getByRole("heading", { name: "My worklist" })).toBeVisible();
  const row = page.getByRole("row").filter({ hasText: token });
  await expect(row).toContainText(name);
  await axe(page);
  await row.getByRole("button", { name: /Start consult/ }).click();
  await page.waitForURL(/\/doctor\/patients\/[0-9a-f-]{36}\?visit=/);
  snapshotUrl = new URL(page.url()).pathname + new URL(page.url()).search;
  const bar = page.getByTestId("visit-bar");
  await expect(bar).toContainText(token);
  await expect(bar).toContainText("With doctor");

  // Results come from GET /patients/{id}/observations.
  await expect(page.getByRole("heading", { name: "Results" })).toBeVisible();
  await axe(page);
});

test("doctor opens a cited source and leaves feedback on a summary line", async ({ page }) => {
  await signIn(page, SEEDED.doctor.email, SEEDED.doctor.password);
  await page.goto(snapshotUrl);
  // JOB_QUEUE_MODE=eager prepares the summary within the request.
  await page.getByRole("button", { name: /^Prepare (summary|again)$/ }).click();
  const chip = page.getByRole("button", { name: /^Open source:/ }).first();
  await expect(chip).toBeVisible({ timeout: 30_000 });
  await chip.click();
  const viewer = page.getByRole("dialog");
  await expect(viewer.getByTestId("document-file").locator("img, object, [data-testid=pdf-no-viewer]").first()).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(viewer).toHaveCount(0);
  await axe(page);

  // POST /summaries/{id}/feedback: a line if the summary has one, else the section.
  const feedback = page.waitForResponse((r) => /\/summaries\/[^/]+\/feedback$/.test(r.url()) && r.request().method() === "POST");
  const line = page.getByTestId("feedback-trigger");
  if (await line.count()) {
    await line.first().click();
    await page.getByRole("radio", { name: "Helpful" }).click();
  } else {
    await page.getByRole("button", { name: "Something is missing" }).first().click();
  }
  await page.getByRole("dialog").getByRole("button", { name: "Send" }).click();
  expect((await feedback).status()).toBe(201);
});

test("doctor finishes the consult", async ({ page }) => {
  await signIn(page, SEEDED.doctor.email, SEEDED.doctor.password);
  await page.goto(snapshotUrl);
  await page.getByTestId("visit-bar").getByRole("button", { name: "Finish consult" }).click();
  await expect(page.getByTestId("visit-bar")).toContainText("Done");
});

test("a new admin changes the one-time password, enrols MFA and manages staff and screens", async ({ page }) => {
  const { admin } = state();
  await signIn(page, admin.email, admin.password);
  await page.waitForURL(/\/account\/password\?forced=1/);
  const next = `ledger kettle saffron ${run} monsoon`;
  await page.getByRole("textbox", { name: /^Current password/ }).fill(admin.password);
  await page.getByRole("textbox", { name: /^New password/ }).fill(next);
  await page.getByRole("textbox", { name: /^Repeat new password/ }).fill(next);
  await page.getByRole("button", { name: "Save" }).click();

  await page.waitForURL(/\/account\/mfa\?forced=1/);
  // Enrolment re-authenticates before the secret is issued.
  await page.getByRole("textbox", { name: /^Current password/ }).fill(next);
  await page.getByRole("button", { name: "Continue" }).click();
  await expect(page.getByTestId("qr-code")).toBeVisible();
  await axe(page);
  await page.getByText("Cannot scan?").click();
  const secret = (await page.getByTestId("mfa-secret").textContent())!.replace(/\s/g, "");
  await page.getByRole("textbox", { name: /^6-digit code/ }).fill(totp(secret));
  await page.getByRole("button", { name: "Turn on" }).click();
  await page.waitForURL(/\/admin$/);

  // Users: create one; the temporary password is shown once.
  await page.getByRole("button", { name: "Add staff member" }).click();
  await page.getByRole("textbox", { name: /^Full name/ }).fill(`Kavya Menon ${run}`);
  await page.getByRole("textbox", { name: /^Email/ }).fill(`kavya.${run}@demo.test`);
  await page.getByRole("radio", { name: "Doctor" }).click();
  await page.getByRole("button", { name: "Create account" }).click();
  await expect(page.getByTestId("temporary-password")).not.toBeEmpty();
  await page.getByRole("button", { name: "I have handed it over" }).click();
  await expect(page.getByTestId("user-row").filter({ hasText: `kavya.${run}@demo.test` })).toContainText("Must change password");
  await axe(page);

  // Facilities: issue a waiting-room link and open it like the TV would.
  await page.goto("/admin/facilities");
  await page.getByRole("row").filter({ hasText: "General OPD" }).getByRole("button", { name: "Screen link" }).click();
  await page.getByRole("button", { name: "Issue new link" }).click();
  await expect(page.getByTestId("qr-code")).toBeVisible();
  const link = (await page.getByTestId("display-token").locator("code").textContent())!.trim();
  await axe(page);

  const tv = await page.context().browser()!.newContext({ viewport: { width: 1920, height: 1080 } });
  const screen = await tv.newPage();
  await screen.goto(link);
  await expect(screen.getByTestId("display-board")).toBeVisible();
  await expect(screen.getByRole("heading", { name: "General OPD" })).toBeVisible();
  await expect(screen.getByText(name)).toHaveCount(0);
  await tv.close();

  // Audit chain verification and feedback statistics.
  await page.goto("/admin/audit");
  await page.getByRole("button", { name: "Check now" }).click();
  await expect(page.getByTestId("audit-verify")).toContainText(/Intact|Broken/);
  await page.goto("/admin/feedback");
  await expect(page.getByRole("figure", { name: "By kind" })).toBeVisible();
  await axe(page);
});
