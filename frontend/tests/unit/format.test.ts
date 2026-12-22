import { describe, expect, it } from "vitest";
import { ageFromDob, formatDate, formatMonth, formatTime, toDate } from "@/lib/format";
import { intlLocale } from "@/lib/i18n/config";
import { interpolate, plural } from "@/lib/i18n/interpolate";

describe("dates", () => {
  it("formats as DD Mon YYYY in every UI language with Western digits", () => {
    expect(formatDate("2026-12-04", intlLocale.en)).toBe("04 Dec 2026");
    for (const tag of [intlLocale.hi, intlLocale.ta, intlLocale.te]) {
      const out = formatDate("2026-12-04", tag);
      expect(out).toMatch(/^04 \S+.* 2026$/);
      expect(out).not.toMatch(/[०-९௦-௯౦-౯]/);
    }
  });

  it("reads a bare calendar date as local midnight (no day shift)", () => {
    const d = toDate("2026-06-12");
    expect(d?.getDate()).toBe(12);
    expect(d?.getMonth()).toBe(5);
  });

  it("returns empty text for missing or invalid input", () => {
    expect(formatDate(null)).toBe("");
    expect(formatDate("not a date")).toBe("");
  });

  it("formats month and 24-hour time", () => {
    expect(formatMonth("2026-06-12", intlLocale.en)).toBe("Jun 2026");
    expect(formatTime(new Date(2026, 0, 1, 9, 5), intlLocale.en)).toBe("09:05");
  });

  it("computes age from date of birth, counting birthdays correctly", () => {
    expect(ageFromDob("1980-12-23", new Date(2026, 11, 22))).toBe(45);
    expect(ageFromDob("1980-12-22", new Date(2026, 11, 22))).toBe(46);
    expect(ageFromDob(null)).toBeNull();
  });
});

describe("messages", () => {
  it("interpolates placeholders and leaves unknown ones visible", () => {
    expect(interpolate("Page {page} of {total}", { page: 2 })).toBe("Page 2 of {total}");
  });

  it("chooses plural forms by locale rules", () => {
    expect(plural("en", 1, "{count} value|{count} values")).toBe("1 value");
    expect(plural("en", 3, "{count} value|{count} values")).toBe("3 values");
  });
});
