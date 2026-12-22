import { apiFetch, apiJson, toApiError } from "./client";
import type { ClinicalItem, DocumentDetail, DocumentRead, DocumentType } from "./types";

export function listDocuments(patientId: string): Promise<DocumentRead[]> {
  return apiJson<DocumentRead[]>(`/documents?patient_id=${encodeURIComponent(patientId)}`);
}

export function getDocument(id: string): Promise<DocumentDetail> {
  return apiJson<DocumentDetail>(`/documents/${encodeURIComponent(id)}`);
}

export function uploadDocument(input: {
  patientId: string;
  file: Blob;
  filename: string;
  docType: DocumentType;
}): Promise<DocumentRead> {
  const form = new FormData();
  form.set("patient_id", input.patientId);
  form.set("file", input.file, input.filename);
  form.set("doc_type", input.docType);
  return apiJson<DocumentRead>("/documents", { method: "POST", body: form });
}

/** POST /documents/{id}/verify with explicit item ids (never "all"). */
export function verifyItems(documentId: string, itemIds: string[]): Promise<DocumentDetail> {
  return apiJson<DocumentDetail>(`/documents/${encodeURIComponent(documentId)}/verify`, {
    method: "POST",
    body: { item_ids: itemIds },
  });
}

/* ------------------------------------------------------------------ */
/* PENDING BACKEND. These endpoints are not in backend/app/api today.   */
/* The UI feature-detects them: a 404/405 is reported as "not available */
/* on this server yet" and the dependent control explains why it is     */
/* disabled. No data is faked.                                          */
/* ------------------------------------------------------------------ */

/**
 * PENDING BACKEND: `GET /documents/{id}/file` streaming the original upload
 * (image or PDF) with the stored content type. Needed by the source viewer
 * and the verification split view.
 */
export async function getDocumentFile(
  id: string,
  signal?: AbortSignal,
): Promise<{ blob: Blob; contentType: string }> {
  const res = await apiFetch(`/documents/${encodeURIComponent(id)}/file`, { signal });
  if (!res.ok) throw await toApiError(res);
  const blob = await res.blob();
  return { blob, contentType: res.headers.get("Content-Type") ?? blob.type };
}

/**
 * PENDING BACKEND: `PATCH /clinical-items/{id}` with
 * `{label?, value?, unit?, date?}` to correct an extracted value; the server
 * should record who changed what and mark the item verified.
 */
export function correctItem(
  itemId: string,
  body: Partial<Pick<ClinicalItem, "label" | "value" | "unit" | "date">>,
): Promise<ClinicalItem> {
  return apiJson<ClinicalItem>(`/clinical-items/${encodeURIComponent(itemId)}`, {
    method: "PATCH",
    body,
  });
}

export type RejectReason = "not_on_document" | "misread" | "duplicate" | "other";

/**
 * PENDING BACKEND: `POST /clinical-items/{id}/reject` with `{reason, note?}`
 * so a wrong extraction is excluded from the snapshot with an audit trail.
 */
export function rejectItem(
  itemId: string,
  body: { reason: RejectReason; note?: string },
): Promise<void> {
  return apiJson<void>(`/clinical-items/${encodeURIComponent(itemId)}/reject`, {
    method: "POST",
    body,
  });
}
