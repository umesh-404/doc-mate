import { describe, expect, it } from "vitest";
import type { ClinicalItem } from "@/lib/api/types";
import {
  analyteKey,
  buildLabSeries,
  flagFor,
  movementOf,
  parseObservationValue,
  referenceRange,
  yDomain,
} from "@/lib/labs/parse";

function obs(id: string, label: string, value: string, unit: string | null, date: string | null, verified = true): ClinicalItem {
  return { id, kind: "observation", label, value, unit, date, verified, source_document_id: `doc-${id}` };
}

describe("parseObservationValue", () => {
  it("rejects a summary line that carries two values and two dates", () => {
    // The old sparkline scraped every number from this and plotted 2026 as a result.
    expect(parseObservationValue("HbA1c 7.1→8.2 (Jun 2026→Dec 2026)", "%")).toBeNull();
    expect(parseObservationValue("7.1→8.2", "%")).toBeNull();
    expect(parseObservationValue("7.1 to 8.2", "%")).toBeNull();
    expect(parseObservationValue("Jun 2026", null)).toBeNull();
  });

  it("parses BP 150/94 as a ratio, not as a date or a fraction", () => {
    expect(parseObservationValue("150/94", "mmHg")).toEqual({ kind: "ratio", values: [150, 94] });
    expect(parseObservationValue("150/94 mmHg", null)).toEqual({ kind: "ratio", values: [150, 94] });
    expect(parseObservationValue("150/94 on 02/12/2026", "mmHg")).toBeNull();
  });

  it("accepts single numbers with comparators and trailing units", () => {
    expect(parseObservationValue("8.2", "%")).toEqual({ kind: "number", value: 8.2, comparator: undefined });
    expect(parseObservationValue("8.2 %", null)).toMatchObject({ kind: "number", value: 8.2 });
    expect(parseObservationValue("<0.5", "mg/dL")).toEqual({ kind: "number", value: 0.5, comparator: "<" });
    expect(parseObservationValue("≥ 90", "mL/min")).toMatchObject({ value: 90, comparator: ">=" });
    expect(parseObservationValue("7.8 x10^9/L", null)).toMatchObject({ value: 7.8 });
  });

  it("never treats a date or a bare year as a value", () => {
    expect(parseObservationValue("12/06/2026", null)).toBeNull();
    expect(parseObservationValue("2026-06-12", null)).toBeNull();
    expect(parseObservationValue("2026", null)).toBeNull();
    expect(parseObservationValue("2026", "mg/dL")).toMatchObject({ value: 2026 });
  });

  it("rejects prose and empty values", () => {
    expect(parseObservationValue("", "%")).toBeNull();
    expect(parseObservationValue(null, "%")).toBeNull();
    expect(parseObservationValue("positive", null)).toBeNull();
    expect(parseObservationValue("8.2 and rising", "%")).toBeNull();
  });
});

describe("analytes and ranges", () => {
  it("normalises common label spellings", () => {
    expect(analyteKey("HbA1c")).toBe("hba1c");
    expect(analyteKey("Glycated haemoglobin (HbA1c)")).toBe("hba1c");
    expect(analyteKey("Blood pressure")).toBe("bp");
  });

  it("applies a typical range only when the unit matches", () => {
    expect(referenceRange("hba1c", "%")).toMatchObject({ low: 4, high: 5.6 });
    expect(referenceRange("hba1c", "mmol/mol")).toBeNull();
  });

  it("flags high and low against the range", () => {
    const r = { low: 4, high: 5.6, source: "typical" as const };
    expect(flagFor(8.2, r)).toBe("H");
    expect(flagFor(3.1, r)).toBe("L");
    expect(flagFor(5, r)).toBeNull();
    expect(flagFor(5, null)).toBeNull();
  });

  it("describes movement by clinical meaning, not direction", () => {
    const r = { low: 4, high: 5.6, source: "typical" as const };
    expect(movementOf(7.1, 8.2, r)).toBe("away_from_range");
    expect(movementOf(8.2, 7.1, r)).toBe("toward_range");
    expect(movementOf(5.0, 5.4, r)).toBe("within_range");
    expect(movementOf(7.1, 8.2, null)).toBe("unknown");
  });
});

describe("buildLabSeries", () => {
  it("builds the HbA1c trend 7.1 to 8.2 from Jun 2026 to Dec 2026 as two dated points", () => {
    const { series, unplotted } = buildLabSeries([
      obs("1", "HbA1c", "7.1", "%", "2026-06-12"),
      obs("2", "HbA1c", "8.2", "%", "2026-12-04", false),
    ]);
    expect(unplotted).toHaveLength(0);
    expect(series).toHaveLength(1);
    const s = series[0]!;
    expect(s.points.map((p) => p.value)).toEqual([7.1, 8.2]);
    expect(s.points.every((p) => p.value < 100)).toBe(true); // no year leaked in
    expect(s.latest.value).toBe(8.2);
    expect(s.latest.flag).toBe("H");
    expect(s.latest.verified).toBe(false);
    expect(s.delta).toBeCloseTo(1.1);
    expect(s.movement).toBe("away_from_range");
    const [lo, hi] = yDomain(s);
    expect(lo).toBeLessThan(4);
    expect(hi).toBeGreaterThan(8.2);
  });

  it("splits BP 150/94 into systolic and diastolic series, both flagged high", () => {
    const { series } = buildLabSeries([obs("bp", "BP", "150/94", "mmHg", "2026-12-04")]);
    const sys = series.find((s) => s.key === "bp-sys");
    const dia = series.find((s) => s.key === "bp-dia");
    expect(sys?.latest.value).toBe(150);
    expect(dia?.latest.value).toBe(94);
    expect(sys?.latest.flag).toBe("H");
    expect(dia?.latest.flag).toBe("H");
  });

  it("lists, but does not plot, values without a date or a single number", () => {
    const { series, unplotted } = buildLabSeries([
      obs("a", "HbA1c", "7.1", "%", null),
      obs("b", "Urine sugar", "trace", null, "2026-12-04"),
      { ...obs("c", "Metformin", "500 mg", "mg", "2026-12-04"), kind: "medication" },
    ]);
    expect(series).toHaveLength(0);
    expect(unplotted.map((u) => u.reason).sort()).toEqual(["no_date", "not_numeric"]);
  });

  it("never mixes units in one series", () => {
    const { series } = buildLabSeries([
      obs("1", "Glucose fasting", "110", "mg/dL", "2026-06-12"),
      obs("2", "Glucose fasting", "6.1", "mmol/L", "2026-12-04"),
    ]);
    expect(series).toHaveLength(2);
  });

  it("orders out-of-range analytes first", () => {
    const { series } = buildLabSeries([
      obs("1", "Creatinine", "1.0", "mg/dL", "2026-12-04"),
      obs("2", "HbA1c", "8.2", "%", "2026-06-12"),
    ]);
    expect(series[0]?.key).toBe("hba1c");
  });
});
