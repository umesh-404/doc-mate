import { API_BASE, ApiError, apiFetch, apiJson, CSRF_COOKIE, CSRF_HEADER, readCookie, refreshSession, toApiError } from "./client";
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

/**
 * `GET /documents/{id}/file`: the original upload with its stored, sniffed
 * Content-Type (CONTRACTS-W2). Read as a blob so the httpOnly session cookie
 * authenticates it and the bytes never get a cacheable URL.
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
 * `PATCH /clinical-items/{id}`: correct an item. The server keeps
 * `original_values` and counts the edit as verified by the editor. A reason
 * (3 to 1000 characters) is required.
 */
export function correctItem(
  itemId: string,
  body: { label?: string; value?: string | null; unit?: string | null; effective_date?: string | null; reason: string },
): Promise<ClinicalItem> {
  return apiJson<ClinicalItem>(`/clinical-items/${encodeURIComponent(itemId)}`, {
    method: "PATCH",
    body,
  });
}

export type RejectReason = "not_on_document" | "misread" | "duplicate" | "other";

/** `POST /clinical-items/{id}/reject` with `{reason}` (3 to 1000 characters). */
export function rejectItem(itemId: string, reason: string): Promise<ClinicalItem> {
  return apiJson<ClinicalItem>(`/clinical-items/${encodeURIComponent(itemId)}/reject`, {
    method: "POST",
    body: { reason },
  });
}

/** `POST /clinical-items/{id}/reset`: back to pending (undo). */
export function resetItem(itemId: string): Promise<ClinicalItem> {
  return apiJson<ClinicalItem>(`/clinical-items/${encodeURIComponent(itemId)}/reset`, { method: "POST" });
}

/**
 * Upload with byte progress. fetch() cannot report upload progress, so this
 * uses XMLHttpRequest with the same rules as apiFetch: same-origin, CSRF
 * header, one silent refresh on 401. Offline (status 0) rejects with a
 * network ApiError so the caller can queue the file instead.
 */
export function uploadDocumentWithProgress(
  input: { patientId: string; file: Blob; filename: string; docType: DocumentType },
  onProgress: (loaded: number, total: number) => void,
  signal?: AbortSignal,
): Promise<DocumentRead> {
  const send = () =>
    new Promise<{ status: number; body: string }>((resolve, reject) => {
      const form = new FormData();
      form.set("patient_id", input.patientId);
      form.set("file", input.file, input.filename);
      form.set("doc_type", input.docType);
      const xhr = new XMLHttpRequest();
      xhr.open("POST", `${API_BASE}/documents`);
      xhr.withCredentials = true;
      xhr.setRequestHeader("Accept", "application/json");
      const csrf = readCookie(CSRF_COOKIE);
      if (csrf) xhr.setRequestHeader(CSRF_HEADER, csrf);
      xhr.upload.onprogress = (e) => {
        if (e.lengthComputable) onProgress(e.loaded, e.total);
      };
      xhr.onload = () => resolve({ status: xhr.status, body: xhr.responseText });
      xhr.onerror = () => reject(new ApiError(0, "network", "network"));
      xhr.onabort = () => reject(new DOMException("aborted", "AbortError"));
      signal?.addEventListener("abort", () => xhr.abort(), { once: true });
      xhr.send(form);
    });
  const toError = (status: number, body: string) =>
    toApiError(new Response(body || null, { status, headers: { "Content-Type": "application/json" } }));
  return (async () => {
    let res = await send();
    if (res.status === 401 && (await refreshSession())) res = await send();
    if (res.status < 200 || res.status >= 300) throw await toError(res.status, res.body);
    return JSON.parse(res.body) as DocumentRead;
  })();
}
