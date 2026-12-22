import { describe, expect, it } from "vitest";
import en from "@/lib/i18n/messages/en";
import hi from "@/lib/i18n/messages/hi";
import ta from "@/lib/i18n/messages/ta";
import te from "@/lib/i18n/messages/te";

type Tree = { [k: string]: string | Tree };

function flatten(tree: Tree, prefix = ""): Record<string, string> {
  const out: Record<string, string> = {};
  for (const [k, v] of Object.entries(tree)) {
    const key = prefix ? `${prefix}.${k}` : k;
    if (typeof v === "string") out[key] = v;
    else Object.assign(out, flatten(v, key));
  }
  return out;
}

const placeholders = (s: string) => (s.match(/\{[a-z]+\}/gi) ?? []).sort().join(",");
const source = flatten(en as unknown as Tree);

describe.each([
  ["hi", hi],
  ["ta", ta],
  ["te", te],
])("%s dictionary", (_name, dict) => {
  const target = flatten(dict as unknown as Tree);

  it("has every key and keeps every placeholder", () => {
    for (const [key, value] of Object.entries(source)) {
      expect(target[key], key).toBeDefined();
      expect(placeholders(target[key] ?? ""), key).toBe(placeholders(value));
    }
  });

  it("keeps the plural form count", () => {
    for (const [key, value] of Object.entries(source)) {
      expect((target[key] ?? "").split("|").length, key).toBe(value.split("|").length);
    }
  });

  it("is actually translated (not an English copy)", () => {
    const same = Object.entries(source).filter(([k, v]) => target[k] === v && /[a-z]{4,}/.test(v) && !/^[A-Z0-9 ·\-{}]+$/.test(v));
    // Brand names, ID labels and abbreviations may legitimately stay identical.
    expect(same.length, same.map(([k]) => k).join(", ")).toBeLessThan(6);
  });

  it("uses no all-caps words outside known abbreviations", () => {
    for (const [key, value] of Object.entries(target)) {
      const caps = (value.match(/\b[A-Z]{3,}\b/g) ?? []).filter(
        (w) => !["OPD", "ABHA", "UHID", "FHIR", "PDF", "HbA1c", "MFA", "JSON", "CERT", "DPDP"].includes(w),
      );
      expect(caps, key).toEqual([]);
    }
  });
});
