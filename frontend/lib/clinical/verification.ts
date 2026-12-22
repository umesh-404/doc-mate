import type { ClinicalItem } from "@/lib/api/types";

/**
 * High-alert medicines: drug classes that ISMP lists as bearing a heightened
 * risk of significant harm when used in error (ISMP List of High-Alert
 * Medications in Community/Ambulatory and Acute Care settings). Matched on
 * generic and common Indian brand names. A match forces an explicit
 * per-item check before confirming; it is never confirmed in bulk.
 */
const HIGH_ALERT_PATTERNS: RegExp[] = [
  /\binsulin\b|\b(glargine|lispro|aspart|detemir|degludec|glulisine)\b|\b(actrapid|mixtard|lantus|humalog|novorapid|huminsulin|basalog)\b/i,
  /\b(warfarin|acenocoumarol|acitrom|heparin|enoxaparin|dalteparin|fondaparinux|clexane|apixaban|rivaroxaban|dabigatran)\b/i,
  /\b(methotrexate)\b/i,
  /\b(morphine|fentanyl|oxycodone|hydromorphone|methadone|buprenorphine|tapentadol|tramadol|pethidine)\b/i,
  /\b(glibenclamide|glyburide|glimepiride|gliclazide|glipizide)\b/i,
  /\b(digoxin|amiodarone)\b/i,
  /\bpotassium chloride\b|\bkcl\b/i,
  /\b(carbamazepine|phenytoin|lithium)\b/i,
];

export function isHighAlertMedication(item: Pick<ClinicalItem, "kind" | "label" | "value"> & { data?: ClinicalItem["data"] }): boolean {
  if (item.kind !== "medication") return false;
  // The formulary match from the extraction layer is authoritative when present.
  if (item.data?.formulary?.high_alert) return true;
  const text = `${item.label} ${item.value ?? ""}`;
  return HIGH_ALERT_PATTERNS.some((re) => re.test(text));
}

export type ConfidenceBand = "high" | "check" | "low";

/** Extraction confidence bands. Unknown confidence is treated as low. */
export function confidenceBand(confidence: number | null | undefined): ConfidenceBand {
  if (confidence === null || confidence === undefined || Number.isNaN(confidence)) return "low";
  if (confidence >= 0.9) return "high";
  if (confidence >= 0.7) return "check";
  return "low";
}

/** Two OCR engines read different text for this item. */
export function readersDisagree(item: Pick<ClinicalItem, "data">): boolean {
  return item.data?.ocr?.agreement === "disagree";
}

/**
 * Items eligible for one-click bulk confirmation: high confidence, not a
 * high-alert medicine, not a reader disagreement, not already reviewed.
 */
export function bulkConfirmable(items: readonly ClinicalItem[], decided: ReadonlySet<string>): ClinicalItem[] {
  return items.filter(
    (i) =>
      !i.verified &&
      (i.review_status ?? "pending") === "pending" &&
      !decided.has(i.id) &&
      confidenceBand(i.confidence) === "high" &&
      !isHighAlertMedication(i) &&
      !readersDisagree(i),
  );
}
