import { describe, expect, it } from "vitest";
import { allergyState } from "@/components/clinical/allergies";
import { matchLines, pageFromLabel, quoteTokens } from "@/components/clinical/SourceViewer";
import type { ClinicalItem, Summary } from "@/lib/api/types";
import { bulkConfirmable, confidenceBand, isHighAlertMedication } from "@/lib/clinical/verification";
import { validateRegister, type RegisterValues } from "@/components/screens/RegisterForm";

const med = (id: string, label: string, confidence: number, verified = false): ClinicalItem => ({
  id,
  kind: "medication",
  label,
  value: null,
  unit: null,
  date: null,
  confidence,
  verified,
  source_document_id: "d",
});

describe("high-alert medicines", () => {
  it("flags insulin, anticoagulants, opioids, sulfonylureas and methotrexate", () => {
    for (const name of ["Inj. Insulin glargine 10U", "Warfarin 5 mg", "Tab Glimepiride 2mg", "Methotrexate 7.5 mg weekly", "Tramadol 50", "Enoxaparin 40 mg"]) {
      expect(isHighAlertMedication(med("x", name, 0.99))).toBe(true);
    }
  });
  it("does not flag ordinary medicines or non-medication items", () => {
    expect(isHighAlertMedication(med("x", "Metformin 500 mg", 0.99))).toBe(false);
    expect(isHighAlertMedication({ kind: "observation", label: "Insulin (fasting)", value: "12" })).toBe(false);
  });
});

describe("bulk confirmation", () => {
  it("excludes low-confidence, unknown-confidence, high-alert, verified and decided items", () => {
    const items = [
      med("ok", "Metformin 500 mg", 0.95),
      med("low", "Telmisartan 40", 0.6),
      { ...med("unknown", "Atorvastatin", 0.95), confidence: null },
      med("ha", "Insulin regular", 0.99),
      med("done", "Amlodipine", 0.99, true),
      med("decided", "Pantoprazole", 0.99),
    ];
    expect(bulkConfirmable(items, new Set(["decided"])).map((i) => i.id)).toEqual(["ok"]);
  });
  it("bands confidence", () => {
    expect(confidenceBand(0.95)).toBe("high");
    expect(confidenceBand(0.8)).toBe("check");
    expect(confidenceBand(0.4)).toBe("low");
    expect(confidenceBand(undefined)).toBe("low");
  });
});

describe("allergy state", () => {
  const allergy = (label: string): ClinicalItem => ({ ...med("a" + label, label, 0.9), kind: "allergy" });
  it("distinguishes not recorded, NKDA and listed", () => {
    expect(allergyState([], undefined)).toEqual({ kind: "unknown" });
    expect(allergyState([allergy("NKDA")], undefined).kind).toBe("nkda");
    expect(allergyState([allergy("Penicillin"), allergy("Sulfa")], undefined)).toMatchObject({
      kind: "listed",
      allergies: [{ label: "Penicillin" }, { label: "Sulfa" }],
    });
  });
  it("falls back to the summary allergy section", () => {
    const summary = {
      sections: [{ key: "allergies", title: "Allergies", items: [{ text: "No known drug allergies", citations: [] }] }],
    } as unknown as Summary;
    expect(allergyState([], summary).kind).toBe("nkda");
  });
});

describe("source viewer matching", () => {
  it("reads page numbers from citation labels", () => {
    expect(pageFromLabel("Lab report p.2")).toBe(2);
    expect(pageFromLabel("Discharge summary, page 3")).toBe(3);
    expect(pageFromLabel("Prescription")).toBeNull();
  });
  it("highlights the line that carries the cited value, not every line with the year", () => {
    const text = "SRL Diagnostics 2026\nHbA1c 8.2 % (4.0-5.6)\nFasting glucose 142 mg/dL\nReported 04/12/2026";
    expect(quoteTokens("HbA1c 8.2")).toContain("8.2");
    expect([...matchLines(text, "HbA1c 8.2")]).toEqual([1]);
  });
});

describe("registration validation", () => {
  const base: RegisterValues = { name: "Lakshmi", sex: "F", ageMode: "age", age: 54, dob: null, phone: "", abha: "", language: "ta" };
  it("requires name, sex and age (no default sex)", () => {
    expect(validateRegister({ ...base, name: " ", sex: null, age: null })).toEqual({ name: true, sex: true, age: true });
    expect(validateRegister(base)).toEqual({});
  });
  it("checks mobile and ABHA formats only when entered", () => {
    expect(validateRegister({ ...base, phone: "12345" }).phone).toBe(true);
    expect(validateRegister({ ...base, phone: "98765 43210" }).phone).toBeUndefined();
    expect(validateRegister({ ...base, abha: "12-3456-7890-1234" }).abha).toBeUndefined();
    expect(validateRegister({ ...base, abha: "1234" }).abha).toBe(true);
  });
});
