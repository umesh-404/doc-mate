/**
 * One date format across the app: DD Mon YYYY ("22 Dec 2026"), with the month
 * name in the UI language and Western digits (see lib/i18n/config.ts).
 * Never call toLocaleDateString() directly; it resolves to en-US in many
 * browsers and produced four different formats on one screen before.
 */

type DateInput = string | number | Date | null | undefined;

export function toDate(input: DateInput): Date | null {
  if (input === null || input === undefined || input === "") return null;
  if (input instanceof Date) return Number.isNaN(input.getTime()) ? null : input;
  // A bare YYYY-MM-DD is a calendar date, not an instant: read it as local
  // midnight so it never shifts a day across time zones.
  if (typeof input === "string" && /^\d{4}-\d{2}-\d{2}$/.test(input)) {
    const [y, m, d] = input.split("-").map(Number) as [number, number, number];
    return new Date(y, m - 1, d);
  }
  const d = new Date(input);
  return Number.isNaN(d.getTime()) ? null : d;
}

const dateFormatters = new Map<string, Intl.DateTimeFormat>();
function dtf(tag: string, opts: Intl.DateTimeFormatOptions): Intl.DateTimeFormat {
  const key = `${tag}|${JSON.stringify(opts)}`;
  let f = dateFormatters.get(key);
  if (!f) {
    f = new Intl.DateTimeFormat(tag, opts);
    dateFormatters.set(key, f);
  }
  return f;
}

/** "22 Dec 2026". Parts are re-ordered explicitly so every locale gets D M Y. */
export function formatDate(input: DateInput, tag = "en-IN-u-nu-latn"): string {
  const d = toDate(input);
  if (!d) return "";
  const parts = dtf(tag, { day: "2-digit", month: "short", year: "numeric" }).formatToParts(d);
  const get = (type: Intl.DateTimeFormatPartTypes) =>
    parts.find((p) => p.type === type)?.value ?? "";
  return `${get("day")} ${get("month")} ${get("year")}`;
}

/** "Dec 2026" for month dividers and chart axes. */
export function formatMonth(input: DateInput, tag = "en-IN-u-nu-latn"): string {
  const d = toDate(input);
  if (!d) return "";
  const parts = dtf(tag, { month: "short", year: "numeric" }).formatToParts(d);
  const get = (type: Intl.DateTimeFormatPartTypes) =>
    parts.find((p) => p.type === type)?.value ?? "";
  return `${get("month")} ${get("year")}`;
}

/** 24-hour clock, "09:42". */
export function formatTime(input: DateInput, tag = "en-IN-u-nu-latn"): string {
  const d = toDate(input);
  if (!d) return "";
  return dtf(tag, { hour: "2-digit", minute: "2-digit", hourCycle: "h23" }).format(d);
}

/** "22 Dec 2026, 09:42". */
export function formatDateTime(input: DateInput, tag = "en-IN-u-nu-latn"): string {
  const d = toDate(input);
  if (!d) return "";
  return `${formatDate(d, tag)}, ${formatTime(d, tag)}`;
}

/** "12 min ago" / "3 days ago" in the UI language. */
export function formatRelative(
  input: DateInput,
  tag = "en-IN-u-nu-latn",
  now: number = Date.now(),
): string {
  const d = toDate(input);
  if (!d) return "";
  const diffSec = Math.round((d.getTime() - now) / 1000);
  const abs = Math.abs(diffSec);
  const rtf = new Intl.RelativeTimeFormat(tag, { numeric: "auto" });
  if (abs < 60) return rtf.format(Math.round(diffSec), "second");
  if (abs < 3600) return rtf.format(Math.round(diffSec / 60), "minute");
  if (abs < 86400) return rtf.format(Math.round(diffSec / 3600), "hour");
  if (abs < 86400 * 45) return rtf.format(Math.round(diffSec / 86400), "day");
  if (abs < 86400 * 365) return rtf.format(Math.round(diffSec / (86400 * 30)), "month");
  return rtf.format(Math.round(diffSec / (86400 * 365)), "year");
}

export function formatNumber(
  value: number,
  tag = "en-IN-u-nu-latn",
  opts: Intl.NumberFormatOptions = {},
): string {
  return new Intl.NumberFormat(tag, { maximumFractionDigits: 2, ...opts }).format(value);
}

/** Age in whole years from a date of birth (calendar-correct). */
export function ageFromDob(dob: DateInput, now: Date = new Date()): number | null {
  const d = toDate(dob);
  if (!d) return null;
  let age = now.getFullYear() - d.getFullYear();
  const m = now.getMonth() - d.getMonth();
  if (m < 0 || (m === 0 && now.getDate() < d.getDate())) age -= 1;
  return age >= 0 ? age : null;
}
