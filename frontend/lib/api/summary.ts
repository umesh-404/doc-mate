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
