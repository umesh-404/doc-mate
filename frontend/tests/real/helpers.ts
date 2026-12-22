import { createHmac } from "node:crypto";
import { readFileSync } from "node:fs";
import { expect, type Page } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";
import { STATE_FILE } from "./global-setup";

export const SEEDED = {
  reception: { email: "reception@demo", password: "demo1234" },
  doctor: { email: "doctor@demo", password: "demo1234" },
};

export function state(): { admin: { email: string; password: string } } {
  return JSON.parse(readFileSync(STATE_FILE, "utf8"));
}

export async function signIn(page: Page, email: string, password: string) {
  await page.goto("/login");
  await page.getByLabel("Email or staff ID").fill(email);
  await page.getByLabel("Password", { exact: true }).fill(password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await page.waitForURL((u) => !u.pathname.startsWith("/login"));
}

export async function axe(page: Page) {
  const results = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"]).analyze();
  const serious = results.violations.filter((v) => v.impact === "serious" || v.impact === "critical");
  expect(serious.map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).join(" | ")}`)).toEqual([]);
}

/** RFC 6238 TOTP (SHA-1, 6 digits, 30 s), the pyotp defaults the API uses. */
export function totp(base32: string, at = Date.now()): string {
  const alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";
  const clean = base32.replace(/[\s=]/g, "").toUpperCase();
  let bits = "";
  for (const c of clean) bits += alphabet.indexOf(c).toString(2).padStart(5, "0");
  const bytes = Buffer.alloc(Math.floor(bits.length / 8));
  for (let i = 0; i < bytes.length; i++) bytes[i] = parseInt(bits.slice(i * 8, i * 8 + 8), 2);
  const counter = Buffer.alloc(8);
  counter.writeBigUInt64BE(BigInt(Math.floor(at / 1000 / 30)));
  const h = createHmac("sha1", bytes).update(counter).digest();
  const o = h[h.length - 1]! & 0xf;
  const code = ((h.readUInt32BE(o) & 0x7fffffff) % 1_000_000).toString();
  return code.padStart(6, "0");
}

/** A real lab report rendered by the browser itself: PNG screenshot and PDF. */
export async function makeReport(page: Page, name: string): Promise<{ png: Buffer; pdf: Buffer }> {
  const html = `<!doctype html><html><body style="font:16px/1.5 sans-serif;padding:32px;width:640px;background:#fff;color:#000">
    <h1 style="font-size:20px">Government District Hospital laboratory</h1>
    <p>Patient: ${name} · Collected 20/12/2026</p>
    <table style="border-collapse:collapse" cellpadding="6">
      <tr><th align=left>Test</th><th align=left>Result</th><th align=left>Reference</th></tr>
      <tr><td>HbA1c</td><td>8.1 %</td><td>4.0 - 5.6</td></tr>
      <tr><td>Fasting glucose</td><td>162 mg/dL</td><td>70 - 100</td></tr>
      <tr><td>Serum creatinine</td><td>1.2 mg/dL</td><td>0.6 - 1.2</td></tr>
    </table></body></html>`;
  const ctx = await page.context().browser()!.newContext({ viewport: { width: 720, height: 420 } });
  const p = await ctx.newPage();
  await p.setContent(html);
  const png = await p.screenshot();
  const pdf = await p.pdf({ format: "A5" });
  await ctx.close();
  return { png, pdf };
}
