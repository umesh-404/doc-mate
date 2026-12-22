import type { ClinicalItem, Summary } from "@/lib/api/types";

export type AllergyState =
  | { kind: "unknown" }
  | { kind: "nkda"; documentId: string | null }
  | { kind: "listed"; allergies: { label: string; verified: boolean; documentId: string | null }[] };

const NKDA = /\b(nkda|nkfa|nil known|allerg(y|ies)\s*:?\s*(nil|none)\b|no (known )?(drug |food )?allerg\w*)/i;

/**
 * Allergy status from structured items first, then the summary's allergy
 * section. "Not recorded" and "No known drug allergies" are different facts
 * and are never collapsed into an empty list.
 */
export function allergyState(items: readonly ClinicalItem[] | undefined, summary: Summary | undefined): AllergyState {
  const listed: { label: string; verified: boolean; documentId: string | null }[] = [];
  let nkdaDoc: string | null | undefined;
  for (const it of items ?? []) {
    if (it.kind !== "allergy") continue;
    const text = [it.label, it.value].filter(Boolean).join(" ");
    if (NKDA.test(text)) {
      nkdaDoc = it.source_document_id;
      continue;
    }
    if (!listed.some((a) => a.label.toLowerCase() === it.label.toLowerCase())) {
      listed.push({ label: it.label, verified: it.verified, documentId: it.source_document_id });
    }
  }
  if (listed.length === 0) {
    const section = summary?.sections.find((s) => s.key === "allergies");
    for (const it of section?.items ?? []) {
      if (NKDA.test(it.text)) {
        nkdaDoc = it.citations[0]?.document_id ?? null;
        continue;
      }
      listed.push({
        label: it.text,
        verified: Boolean(it.verified),
        documentId: it.citations[0]?.document_id ?? null,
      });
    }
  }
  if (listed.length > 0) return { kind: "listed", allergies: listed };
  if (nkdaDoc !== undefined) return { kind: "nkda", documentId: nkdaDoc };
  return { kind: "unknown" };
}
