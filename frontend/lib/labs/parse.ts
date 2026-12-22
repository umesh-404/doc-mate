/**
 * Lab observations for trend display.
 *
 * Safety rules (these replace the old sparkline that scraped every number out
 * of a free-text summary line and plotted "2026" as a result):
 *
 * 1. Only structured observations are charted: one ClinicalItem with a
 *    label, a value, a unit and a date. Summary prose is never parsed.
 * 2. A value is accepted only if the whole field is one number (optionally
 *    with a comparator and a trailing unit) or a blood-pressure style ratio.
 *    Anything else ("7.1 to 8.2", "150/94 on 02/12/2026") is rejected, kept
 *    in the table as text, and never plotted.
 * 3. A date is never a value: date-shaped strings and bare year-like integers
 *    without a unit are rejected.
 * 4. A point without a date is listed but not plotted (time is a true scale).
 * 5. Colour follows clinical meaning: position against the reference range,
 *    and movement toward or away from it. "Up" is not automatically bad.
 */

import type { ClinicalItem } from "@/lib/api/types";
import { toDate } from "@/lib/format";

export type Comparator = "<" | ">" | "<=" | ">=";

export type ParsedValue =
  | { kind: "number"; value: number; comparator?: Comparator }
  | { kind: "ratio"; values: [number, number] };

const NUMBER = String.raw`(-?\d+(?:\.\d+)?)`;
const COMPARATOR = String.raw`(<=|>=|≤|≥|<|>)?`;
const DATE_LIKE = /\b\d{1,4}[/.-]\d{1,2}[/.-]\d{1,4}\b/;
const MONTH_WORD =
  /\b(jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\b/i;

function normaliseComparator(raw: string | undefined): Comparator | undefined {
  if (!raw) return undefined;
  if (raw === "≤") return "<=";
  if (raw === "≥") return ">=";
  return raw as Comparator;
}

/** Remainder after the number must be a unit, not more data. */
function isUnitRemainder(rest: string): boolean {
  const r = rest.trim();
  if (r === "") return true;
  if (/^[^\d]+$/.test(r)) return !MONTH_WORD.test(r) && !/\b(to|and|from|on)\b/i.test(r);
  // Scientific units such as "x10^9/L" or "×10³/µL".
  return /^[x×]\s*10(\^\d+|[⁰¹²³⁴⁵⁶⁷⁸⁹]+)\s*\/?\s*[a-zµμ]*$/i.test(r);
}

export function parseObservationValue(
  raw: string | null | undefined,
  unit?: string | null,
): ParsedValue | null {
  if (raw === null || raw === undefined) return null;
  const text = String(raw).trim();
  if (text === "" || text.length > 40) return null;
  if (DATE_LIKE.test(text) || MONTH_WORD.test(text)) return null;
  if (/→|->|–|—|\bto\b/i.test(text)) return null;

  const ratio = new RegExp(String.raw`^(\d{2,3})\s*/\s*(\d{2,3})(.*)$`).exec(text);
  if (ratio) {
    if (!isUnitRemainder(ratio[3] ?? "")) return null;
    return { kind: "ratio", values: [Number(ratio[1]), Number(ratio[2])] };
  }

  const single = new RegExp(String.raw`^${COMPARATOR}\s*${NUMBER}(.*)$`).exec(text);
  if (!single) return null;
  const value = Number(single[2]);
  if (!Number.isFinite(value)) return null;
  if (!isUnitRemainder(single[3] ?? "")) return null;
  // A bare four-digit integer with no unit anywhere is far more likely a year
  // that leaked into the value field than a measurement.
  const hasUnit = Boolean(unit?.trim()) || (single[3] ?? "").trim() !== "";
  if (!hasUnit && /^(19|20)\d{2}$/.test(single[2] ?? "")) return null;
  return { kind: "number", value, comparator: normaliseComparator(single[1]) };
}

/* ------------------------------------------------------------------ */
/* Analytes                                                            */
/* ------------------------------------------------------------------ */

export interface AnalyteDef {
  key: string;
  /** Display label (clinical abbreviation, not translated). */
  label: string;
  /** Units the reference range applies to, compared case-insensitively. */
  units: string[];
  low?: number;
  high?: number;
  /** Optional sex-specific ranges, used only when the sex is known. */
  bySex?: Partial<Record<"M" | "F", { low?: number; high?: number }>>;
}

/**
 * Typical adult reference intervals, used only when the lab report's own
 * range was not captured. The UI always labels them as "typical adult range,
 * not from this report". Sources: ADA Standards of Care (HbA1c, fasting
 * glucose), KDIGO 2024 (eGFR), ACC/AHA 2017 (blood pressure), common Indian
 * laboratory intervals for the rest. Lab-specific ranges should replace these
 * once the backend stores `ref_low`/`ref_high` per observation.
 */
export const ANALYTES: AnalyteDef[] = [
  { key: "hba1c", label: "HbA1c", units: ["%"], low: 4.0, high: 5.6 },
  { key: "fbs", label: "Fasting glucose", units: ["mg/dl"], low: 70, high: 99 },
  { key: "ppbs", label: "Post-prandial glucose", units: ["mg/dl"], high: 140 },
  { key: "creatinine", label: "Creatinine", units: ["mg/dl"], low: 0.6, high: 1.2 },
  { key: "egfr", label: "eGFR", units: ["ml/min/1.73m2", "ml/min/1.73m²", "ml/min"], low: 90 },
  { key: "ldl", label: "LDL cholesterol", units: ["mg/dl"], high: 100 },
  { key: "hdl", label: "HDL cholesterol", units: ["mg/dl"], low: 40 },
  { key: "tg", label: "Triglycerides", units: ["mg/dl"], high: 150 },
  { key: "tsh", label: "TSH", units: ["miu/l", "µiu/ml", "uiu/ml"], low: 0.4, high: 4.0 },
  { key: "potassium", label: "Potassium", units: ["mmol/l", "meq/l"], low: 3.5, high: 5.1 },
  { key: "sodium", label: "Sodium", units: ["mmol/l", "meq/l"], low: 135, high: 145 },
  {
    key: "hb",
    label: "Haemoglobin",
    units: ["g/dl"],
    bySex: { M: { low: 13, high: 17 }, F: { low: 12, high: 15 } },
  },
  { key: "bp-sys", label: "Systolic BP", units: ["mmhg"], low: 90, high: 120 },
  { key: "bp-dia", label: "Diastolic BP", units: ["mmhg"], low: 60, high: 80 },
];

const ALIASES: Record<string, string> = {
  hba1c: "hba1c",
  a1c: "hba1c",
  glycatedhaemoglobin: "hba1c",
  glycatedhemoglobin: "hba1c",
  glycosylatedhaemoglobin: "hba1c",
  fbs: "fbs",
  fastingbloodsugar: "fbs",
  fastingglucose: "fbs",
  fastingplasmaglucose: "fbs",
  fastingbloodglucose: "fbs",
  glucosefasting: "fbs",
  bloodsugarfasting: "fbs",
  fpg: "fbs",
  ppbs: "ppbs",
  postprandialbloodsugar: "ppbs",
  postprandialglucose: "ppbs",
  glucosepostprandial: "ppbs",
  glucosepp: "ppbs",
  creatinine: "creatinine",
  serumcreatinine: "creatinine",
  screatinine: "creatinine",
  egfr: "egfr",
  ldl: "ldl",
  ldlcholesterol: "ldl",
  ldlc: "ldl",
  hdl: "hdl",
  hdlcholesterol: "hdl",
  triglycerides: "tg",
  tg: "tg",
  tsh: "tsh",
  potassium: "potassium",
  k: "potassium",
  serumpotassium: "potassium",
  sodium: "sodium",
  na: "sodium",
  serumsodium: "sodium",
  hb: "hb",
  hgb: "hb",
  haemoglobin: "hb",
  hemoglobin: "hb",
  bp: "bp",
  bloodpressure: "bp",
};

const compactLabel = (s: string) => s.toLowerCase().replace(/[^a-z0-9]/g, "");

/**
 * Canonical analyte key. Tries the whole label, then the text outside and
 * inside a parenthesis ("Glycated haemoglobin (HbA1c)"), so a report's long
 * name and its abbreviation land in the same series.
 */
export function analyteKey(label: string): string {
  const whole = compactLabel(label);
  if (ALIASES[whole]) return ALIASES[whole];
  const paren = /^(.*?)\(([^)]*)\)(.*)$/.exec(label);
  if (paren) {
    for (const part of [`${paren[1]}${paren[3]}`, paren[2] ?? ""]) {
      const key = ALIASES[compactLabel(part)];
      if (key) return key;
    }
  }
  return whole;
}

export function analyteDef(key: string): AnalyteDef | undefined {
  return ANALYTES.find((a) => a.key === key);
}

function normUnit(u: string | null | undefined): string {
  return (u ?? "").toLowerCase().replace(/\s+/g, "");
}

export interface RefRange {
  low?: number;
  high?: number;
  /**
   * "report": printed on the lab report (from the extraction layer).
   * "typical": a typical adult range, from the server's lab-defaults table
   * or this file; always labelled as not from the report.
   */
  source: "report" | "typical";
}

/** A server-supplied range (ClinicalItem.data.reference_range) as a RefRange. */
export function rangeFromServer(r: ReferenceRangeIn | null | undefined): RefRange | null {
  if (!r) return null;
  const low = typeof r.low === "number" && Number.isFinite(r.low) ? r.low : undefined;
  const high = typeof r.high === "number" && Number.isFinite(r.high) ? r.high : undefined;
  if (low === undefined && high === undefined) return null;
  return { low, high, source: r.source === "report" ? "report" : "typical" };
}

type ReferenceRangeIn = { low: number | null; high: number | null; source: "report" | "typical" };

export function referenceRange(
  key: string,
  unit: string | null | undefined,
  sex?: string | null,
): RefRange | null {
  const def = analyteDef(key);
  if (!def) return null;
  // A range only applies in the unit it was written for.
  if (!def.units.includes(normUnit(unit))) return null;
  if (def.bySex) {
    const s = sex === "M" || sex === "F" ? sex : null;
    const r = s ? def.bySex[s] : undefined;
    return r ? { ...r, source: "typical" } : null;
  }
  if (def.low === undefined && def.high === undefined) return null;
  return { low: def.low, high: def.high, source: "typical" };
}

/** H/L against the range; "A" is abnormal with no direction (report flag). */
export type Flag = "H" | "L" | "A" | null;

export function flagFor(value: number, range: RefRange | null): Flag {
  if (!range) return null;
  if (range.high !== undefined && value > range.high) return "H";
  if (range.low !== undefined && value < range.low) return "L";
  return null;
}

/* ------------------------------------------------------------------ */
/* Series                                                              */
/* ------------------------------------------------------------------ */

export interface LabPoint {
  itemId: string;
  value: number;
  comparator?: Comparator;
  /** ISO date (YYYY-MM-DD or full ISO) as provided. */
  date: string;
  time: number;
  verified: boolean;
  documentId: string;
  flag: Flag;
  /** The report's own flag, which wins over a computed one. */
  serverFlag?: Flag;
  /** The range printed on this point's report, if captured. */
  reportRange?: RefRange | null;
  page?: number | null;
  bbox?: [number, number, number, number] | null;
}

export interface UnplottedObservation {
  itemId: string;
  label: string;
  rawValue: string;
  unit: string | null;
  date: string | null;
  verified: boolean;
  documentId: string;
  reason: "no_date" | "not_numeric";
  flag?: Flag;
  page?: number | null;
  bbox?: [number, number, number, number] | null;
}

export type Movement = "toward_range" | "away_from_range" | "within_range" | "stable" | "unknown";

export interface LabSeries {
  key: string;
  label: string;
  unit: string;
  range: RefRange | null;
  points: LabPoint[];
  latest: LabPoint;
  previous: LabPoint | null;
  delta: number | null;
  movement: Movement;
}

function distanceOutside(value: number, range: RefRange): number {
  if (range.high !== undefined && value > range.high) return value - range.high;
  if (range.low !== undefined && value < range.low) return range.low - value;
  return 0;
}

/**
 * Clinical meaning of the last change. Toward the range is improving; away is
 * worsening; inside the range is fine whatever the direction.
 */
export function movementOf(prev: number, latest: number, range: RefRange | null): Movement {
  if (!range) return "unknown";
  const before = distanceOutside(prev, range);
  const after = distanceOutside(latest, range);
  if (after === 0) return "within_range";
  const eps = Math.max(Math.abs(latest), 1) * 0.005;
  if (Math.abs(after - before) <= eps) return "stable";
  return after < before ? "toward_range" : "away_from_range";
}

export interface BuildResult {
  series: LabSeries[];
  unplotted: UnplottedObservation[];
}

export function buildLabSeries(
  items: readonly ClinicalItem[],
  opts: { sex?: string | null } = {},
): BuildResult {
  type Acc = { key: string; label: string; unit: string; points: LabPoint[] };
  const groups = new Map<string, Acc>();
  const unplotted: UnplottedObservation[] = [];

  const push = (key: string, label: string, unit: string, point: LabPoint) => {
    // Different units never share a series (no silent conversion).
    const id = `${key}|${normUnit(unit)}`;
    let g = groups.get(id);
    if (!g) {
      g = { key, label, unit, points: [] };
      groups.set(id, g);
    }
    g.points.push(point);
  };

  for (const item of items) {
    if (item.kind !== "observation") continue;
    const parsed = parseObservationValue(item.value, item.unit);
    const date = toDate(item.date ?? null);
    const data = item.data ?? null;
    const serverFlag = toFlag(data?.flag);
    const reportRange = rangeFromServer(data?.reference_range ?? null);
    const extra = { page: data?.citation?.page ?? null, bbox: data?.citation?.bbox ?? null };
    const base = {
      ...extra,
      flag: serverFlag,
      itemId: item.id,
      label: item.label,
      rawValue: item.value ?? "",
      unit: item.unit ?? null,
      date: item.date ?? null,
      verified: item.verified,
      documentId: item.source_document_id,
    };
    if (!parsed) {
      unplotted.push({ ...base, reason: "not_numeric" });
      continue;
    }
    if (!date || !item.date) {
      unplotted.push({ ...base, reason: "no_date" });
      continue;
    }
    const key = analyteKey(item.label);
    const unit = item.unit ?? "";
    if (parsed.kind === "ratio") {
      if (key !== "bp") {
        unplotted.push({ ...base, reason: "not_numeric" });
        continue;
      }
      const [sys, dia] = parsed.values;
      const common = {
        ...extra,
        itemId: item.id,
        date: item.date,
        time: date.getTime(),
        verified: item.verified,
        documentId: item.source_document_id,
      };
      push("bp-sys", "Systolic BP", unit || "mmHg", { ...common, value: sys, flag: null });
      push("bp-dia", "Diastolic BP", unit || "mmHg", { ...common, value: dia, flag: null });
      continue;
    }
    const def = analyteDef(key);
    // The server's value_num is the same number parsed once on the server;
    // it is used only when the value passed the local checks above.
    const serverNum = typeof data?.value_num === "number" && Number.isFinite(data.value_num) ? data.value_num : null;
    push(key, def?.label ?? item.label, unit, {
      ...extra,
      serverFlag,
      reportRange,
      itemId: item.id,
      value: serverNum ?? parsed.value,
      comparator: parsed.comparator,
      date: item.date,
      time: date.getTime(),
      verified: item.verified,
      documentId: item.source_document_id,
      flag: null,
    });
  }

  const series: LabSeries[] = [];
  for (const g of groups.values()) {
    // The latest report's own range wins; otherwise the server's typical
    // range for the latest point; otherwise the built-in typical range.
    const sortedByTime = [...g.points].sort((a, b) => a.time - b.time);
    const newest = sortedByTime[sortedByTime.length - 1];
    const range =
      (newest?.reportRange?.source === "report" ? newest.reportRange : null) ??
      newest?.reportRange ??
      referenceRange(g.key, g.unit, opts.sex);
    // Sort by time; drop exact duplicates (same date and value from the same
    // report extracted twice) but keep same-day repeats with different values.
    const seen = new Set<string>();
    const points = g.points
      .sort((a, b) => a.time - b.time)
      .filter((p) => {
        const k = `${p.time}|${p.value}`;
        if (seen.has(k)) return false;
        seen.add(k);
        return true;
      })
      .map((p) => ({ ...p, flag: p.serverFlag ?? flagFor(p.value, p.reportRange ?? range) }));
    const latest = points[points.length - 1];
    if (!latest) continue;
    const previous = points.length > 1 ? (points[points.length - 2] ?? null) : null;
    series.push({
      key: g.key,
      label: g.label,
      unit: g.unit,
      range,
      points,
      latest,
      previous,
      delta: previous ? round(latest.value - previous.value) : null,
      movement: previous ? movementOf(previous.value, latest.value, range) : "unknown",
    });
  }

  // Out-of-range first, then most recent.
  series.sort((a, b) => {
    const fa = a.latest.flag ? 0 : 1;
    const fb = b.latest.flag ? 0 : 1;
    if (fa !== fb) return fa - fb;
    return b.latest.time - a.latest.time;
  });
  return { series, unplotted };
}

function toFlag(f: string | null | undefined): Flag {
  return f === "H" || f === "L" || f === "A" ? f : null;
}

function round(n: number): number {
  return Math.round(n * 1000) / 1000;
}

/** Y domain that always contains the reference band and every point. */
export function yDomain(series: Pick<LabSeries, "points" | "range">): [number, number] {
  const values = series.points.map((p) => p.value);
  if (series.range?.low !== undefined) values.push(series.range.low);
  if (series.range?.high !== undefined) values.push(series.range.high);
  let min = Math.min(...values);
  let max = Math.max(...values);
  if (min === max) {
    const pad = Math.abs(min) * 0.1 || 1;
    min -= pad;
    max += pad;
  }
  const pad = (max - min) * 0.12;
  return [min - pad, max + pad];
}
