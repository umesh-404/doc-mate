import { apiJson } from "./client";
import type { InteractionReport, PlainSummary, Summary, SummaryGenerateResponse } from "./types";

export type SummaryLang = "en" | "hi" | "ta" | "te";

export function getSummary(patientId: string): Promise<Summary> {
  return apiJson<Summary>(`/patients/${encodeURIComponent(patientId)}/summary`);
}

export function generateSummary(patientId: string): Promise<SummaryGenerateResponse> {
  return apiJson<SummaryGenerateResponse>(
    `/patients/${encodeURIComponent(patientId)}/summary`,
    { method: "POST" },
  );
}

export function getTranslatedSummary(patientId: string, lang: SummaryLang): Promise<Summary> {
  return apiJson<Summary>(
    `/patients/${encodeURIComponent(patientId)}/summary/translated?lang=${lang}`,
  );
}

export function getPlainSummary(patientId: string, lang: SummaryLang): Promise<PlainSummary> {
  return apiJson<PlainSummary>(
    `/patients/${encodeURIComponent(patientId)}/summary/plain?lang=${lang}`,
  );
}

export function getInteractions(patientId: string): Promise<InteractionReport> {
  return apiJson<InteractionReport>(`/patients/${encodeURIComponent(patientId)}/interactions`);
}

/** FHIR R4 bundle as a file download (audited server-side). */
export async function getFhirBundle(patientId: string): Promise<Blob> {
  const { apiFetch, toApiError } = await import("./client");
  const res = await apiFetch(`/patients/${encodeURIComponent(patientId)}/fhir`);
  if (!res.ok) throw await toApiError(res);
  return res.blob();
}

export type FeedbackKind = "wrong" | "missing" | "unclear" | "helpful";
export const FEEDBACK_KINDS: readonly FeedbackKind[] = ["wrong", "missing", "unclear", "helpful"];

/**
 * `POST /summaries/{id}/feedback` (doctor). `item_index` is null for
 * section-level feedback such as "missing". Note at most 500 characters.
 */
export function sendSummaryFeedback(
  summaryId: string,
  body: { section_key: string; item_index: number | null; kind: FeedbackKind; note: string | null },
): Promise<{ id: string; created_at: string }> {
  return apiJson(`/summaries/${encodeURIComponent(summaryId)}/feedback`, { method: "POST", body });
}
