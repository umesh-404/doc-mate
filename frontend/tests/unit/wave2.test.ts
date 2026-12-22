import { describe, expect, it } from "vitest";
import { encode } from "uqr";
import { backoff } from "@/components/display/DisplayBoard";
import { groupSecret } from "@/components/screens/MfaSetup";
import { normaliseFeedbackStats } from "@/lib/api/admin";
import { canTransition } from "@/lib/api/platform";
import type { ClinicalItem } from "@/lib/api/types";
import { bulkConfirmable, isHighAlertMedication, readersDisagree } from "@/lib/clinical/verification";
import { buildLabSeries, rangeFromServer } from "@/lib/labs/parse";

const obs = (id: string, label: string, value: string, date: string, data?: ClinicalItem["data"]): ClinicalItem => ({
  id,
  kind: "observation",
  label,
  value,
  unit: "mg/dL",
  date,
  confidence: 0.95,
  verified: true,
  source_document_id: "doc-1",
  data,
});

describe("server-supplied lab data", () => {
  it("reads a report range and keeps its source", () => {
    expect(rangeFromServer({ low: 70, high: 100, source: "report" })).toEqual({ low: 70, high: 100, source: "report" });
    expect(rangeFromServer({ low: null, high: null, source: "typical" })).toBeNull();
  });

  it("prefers the latest report's own range over the built-in typical one, and the report's flag", () => {
    const { series } = buildLabSeries(
      [
        obs("a", "Fasting glucose", "96", "2026-10-01", { reference_range: { low: 60, high: 90, text: null, source: "report" } }),
        obs("b", "Fasting glucose", "95", "2026-11-01", {
          reference_range: { low: 60, high: 90, text: null, source: "report" },
          flag: "A",
          citation: { page: 2, bbox: [0.1, 0.2, 0.3, 0.25], quote: "FBS 95" },
        }),
      ],
      {},
    );
    const s = series[0]!;
    expect(s.range?.source).toBe("report");
    expect(s.range?.high).toBe(90);
    expect(s.latest.flag).toBe("A");
    expect(s.latest.page).toBe(2);
    expect(s.points[0]!.flag).toBe("H");
  });
});

describe("verification safety", () => {
  const med = (data?: ClinicalItem["data"]): ClinicalItem => ({ ...obs("m", "Metformin 500 mg", "", "2026-11-01", data), kind: "medication", confidence: 0.99, verified: false });

  it("honours the formulary's high-alert flag even when the name is not on the local list", () => {
    expect(isHighAlertMedication(med({ formulary: { matched: true, name: "x", high_alert: true, source: "nlem" } }))).toBe(true);
  });

  it("never bulk-confirms a value the two readers disagree on", () => {
    const disagree = med({ ocr: { engines: ["a", "b"], agreement: "disagree", alternatives: ["Metformin 850 mg"] } });
    expect(readersDisagree(disagree)).toBe(true);
    expect(bulkConfirmable([disagree, med()], new Set())).toHaveLength(1);
  });
});

describe("visit transitions", () => {
  it("allows only the documented moves", () => {
    expect(canTransition("waiting", "in_consult")).toBe(true);
    expect(canTransition("in_consult", "done")).toBe(true);
    expect(canTransition("done", "waiting")).toBe(false);
    expect(canTransition("no_show", "waiting")).toBe(true);
    expect(canTransition("in_consult", "waiting")).toBe(false);
  });
});

describe("waiting-room display", () => {
  it("backs off exponentially with jitter and a 2 minute cap", () => {
    for (let i = 0; i < 20; i++) {
      expect(backoff(0)).toBeGreaterThanOrEqual(4000);
      expect(backoff(0)).toBeLessThanOrEqual(6000);
      expect(backoff(10)).toBeLessThanOrEqual(144_000);
      expect(backoff(10)).toBeGreaterThanOrEqual(96_000);
    }
  });
});

describe("two-step sign-in", () => {
  it("groups the key in fours for typing", () => {
    expect(groupSecret("JBSWY3DPEHPK3PXP")).toBe("JBSW Y3DP EHPK 3PXP");
  });

  it("encodes an otpauth URI with a quiet zone", () => {
    const qr = encode("otpauth://totp/Doc-mate:a%40b.in?secret=JBSWY3DPEHPK3PXP&issuer=Doc-mate", { ecc: "M", border: 4 });
    expect(qr.size).toBe(qr.data.length);
    // 4-module white border on every side.
    expect(qr.data[0]!.every((v) => v === false)).toBe(true);
    expect(qr.data[3]!.every((v) => v === false)).toBe(true);
    expect(qr.data[4]!.some((v) => v === true)).toBe(true);
  });
});

describe("feedback statistics reader", () => {
  it("reads the kind map and the section list", () => {
    expect(normaliseFeedbackStats({ total: 4, by_kind: { wrong: 3, helpful: 1 }, by_section: [{ section_key: "labs", total: 2, by_kind: {} }], latest: [] })).toEqual({
      total: 4,
      byKind: [
        { key: "wrong", count: 3 },
        { key: "helpful", count: 1 },
      ],
      bySection: [{ key: "labs", count: 2 }],
      latest: [],
    });
  });
});
