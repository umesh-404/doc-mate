"use client";

/**
 * TanStack Query hooks over lib/api/*. Query keys hold ids and literals only
 * (never names or clinical values), because they are stored in clear as the
 * offline cache's index.
 */

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import * as admin from "@/lib/api/admin";
import { ApiError } from "@/lib/api/client";
import * as docs from "@/lib/api/documents";
import * as patients from "@/lib/api/patients";
import * as platform from "@/lib/api/platform";
import * as summary from "@/lib/api/summary";
import type {
  ClinicalItem,
  DocumentDetail,
  DocumentRead,
  DocumentType,
  NewPatient,
  Patient,
} from "@/lib/api/types";
import { IN_FLIGHT_STATUSES } from "@/lib/api/types";
import { enqueueCreatePatient, enqueueUpload, enqueueVerify } from "@/lib/offline/outbox";

export const qk = {
  patients: (page: number) => ["patients", page] as const,
  patient: (id: string) => ["patient", id] as const,
  documents: (patientId: string) => ["documents", patientId] as const,
  document: (id: string) => ["document", id] as const,
  observations: (patientId: string) => ["observations", patientId] as const,
  summary: (patientId: string) => ["summary", patientId] as const,
  translated: (patientId: string, lang: string) => ["summary", patientId, "translated", lang] as const,
  plain: (patientId: string, lang: string) => ["summary", patientId, "plain", lang] as const,
  interactions: (patientId: string) => ["interactions", patientId] as const,
  queue: (date: string, mine: boolean) => ["queue", date, mine] as const,
  audit: ["audit"] as const,
  users: ["users"] as const,
};

/** A write the server has not seen yet is never shown as saved. */
export type WriteResult<T> = { queued: false; data: T } | { queued: true };

function isOfflineFailure(err: unknown): boolean {
  if (typeof navigator !== "undefined" && navigator.onLine === false) return true;
  return err instanceof ApiError && err.isNetwork;
}

async function writeOrQueue<T>(
  send: () => Promise<T>,
  queue: () => Promise<unknown>,
): Promise<WriteResult<T>> {
  try {
    return { queued: false, data: await send() };
  } catch (err) {
    if (!isOfflineFailure(err)) throw err;
    await queue();
    return { queued: true };
  }
}

/* ---- patients ---- */

export function usePatients(page: number) {
  return useQuery({
    queryKey: qk.patients(page),
    queryFn: () => patients.listPatients(page),
    placeholderData: (prev) => prev,
  });
}

export function usePatient(id: string) {
  return useQuery({ queryKey: qk.patient(id), queryFn: () => patients.getPatient(id), enabled: !!id });
}

export function useCreatePatient() {
  const qc = useQueryClient();
  return useMutation<WriteResult<Patient> & { localPatientId?: string }, ApiError, NewPatient>({
    mutationFn: async (body) => {
      let localPatientId: string | undefined;
      const result = await writeOrQueue(
        () => patients.createPatient(body),
        async () => {
          localPatientId = (await enqueueCreatePatient(body)).localPatientId;
        },
      );
      return { ...result, localPatientId };
    },
    onSuccess: () => qc.invalidateQueries({ queryKey: ["patients"] }),
  });
}

/* ---- documents ---- */

export function useDocuments(patientId: string) {
  return useQuery({
    queryKey: qk.documents(patientId),
    queryFn: () => docs.listDocuments(patientId),
    enabled: !!patientId,
    // Poll only while something is being read, with a gentle interval.
    refetchInterval: (q) =>
      (q.state.data as DocumentRead[] | undefined)?.some((d) => IN_FLIGHT_STATUSES.includes(d.status))
        ? 5000
        : false,
  });
}

export function useDocument(id: string | null) {
  return useQuery({
    queryKey: qk.document(id ?? ""),
    queryFn: () => docs.getDocument(id as string),
    enabled: !!id,
  });
}

/**
 * All clinical items for a patient, gathered from each readable document.
 * PENDING BACKEND: a single `GET /patients/{id}/observations` would replace
 * this fan-out; until then it is bounded to the 30 most recent documents.
 */
export function usePatientItems(patientId: string, documents: DocumentRead[] | undefined) {
  const readable = (documents ?? [])
    .filter((d) => d.status === "extracted" || d.status === "verified")
    .slice(0, 30);
  return useQuery({
    queryKey: [...qk.observations(patientId), readable.map((d) => `${d.id}:${d.status}`).join(",")],
    queryFn: async () => {
      const details = await Promise.all(readable.map((d) => docs.getDocument(d.id)));
      return details.flatMap((d) => d.items) as ClinicalItem[];
    },
    enabled: !!patientId && documents !== undefined,
  });
}

export function useUploadDocument(patientId: string) {
  const qc = useQueryClient();
  return useMutation<WriteResult<DocumentRead>, ApiError, { file: File; docType: DocumentType }>({
    mutationFn: ({ file, docType }) =>
      writeOrQueue(
        () => docs.uploadDocument({ patientId, file, filename: file.name, docType }),
        () => enqueueUpload({ patientId, file, filename: file.name, docType }),
      ),
    onSuccess: () => qc.invalidateQueries({ queryKey: qk.documents(patientId) }),
  });
}

export function useVerifyItems(document: DocumentDetail | undefined, label: string) {
  const qc = useQueryClient();
  return useMutation<WriteResult<DocumentDetail>, ApiError, string[]>({
    mutationFn: (itemIds) => {
      if (!document) throw new ApiError(0, "no_document", "no document");
      return writeOrQueue(
        () => docs.verifyItems(document.id, itemIds),
        () => enqueueVerify({ documentId: document.id, itemIds, label }),
      );
    },
    onSuccess: (result) => {
      if (!document) return;
      if (!result.queued) qc.setQueryData(qk.document(document.id), result.data);
      void qc.invalidateQueries({ queryKey: qk.documents(document.patient_id) });
      void qc.invalidateQueries({ queryKey: qk.observations(document.patient_id) });
    },
  });
}

export function useCorrectItem(documentId: string) {
  const qc = useQueryClient();
  return useMutation<
    ClinicalItem,
    ApiError,
    { itemId: string; body: Partial<Pick<ClinicalItem, "label" | "value" | "unit" | "date">> }
  >({
    mutationFn: ({ itemId, body }) => docs.correctItem(itemId, body),
    onSuccess: () => qc.invalidateQueries({ queryKey: qk.document(documentId) }),
  });
}

export function useRejectItem(documentId: string) {
  const qc = useQueryClient();
  return useMutation<void, ApiError, { itemId: string; reason: docs.RejectReason; note?: string }>({
    mutationFn: ({ itemId, reason, note }) => docs.rejectItem(itemId, { reason, note }),
    onSuccess: () => qc.invalidateQueries({ queryKey: qk.document(documentId) }),
  });
}

/* ---- summary ---- */

export function useSummary(patientId: string, polling: boolean) {
  return useQuery({
    queryKey: qk.summary(patientId),
    queryFn: () => summary.getSummary(patientId),
    enabled: !!patientId,
    refetchInterval: polling ? 3000 : false,
  });
}

export function useGenerateSummary(patientId: string) {
  return useMutation({ mutationFn: () => summary.generateSummary(patientId) });
}

export function useTranslatedSummary(patientId: string, lang: summary.SummaryLang | null) {
  return useQuery({
    queryKey: qk.translated(patientId, lang ?? "en"),
    queryFn: () => summary.getTranslatedSummary(patientId, lang as summary.SummaryLang),
    enabled: !!patientId && !!lang && lang !== "en",
  });
}

export function usePlainSummary(patientId: string, lang: summary.SummaryLang, enabled: boolean) {
  return useQuery({
    queryKey: qk.plain(patientId, lang),
    queryFn: () => summary.getPlainSummary(patientId, lang),
    enabled: !!patientId && enabled,
  });
}

export function useInteractions(patientId: string) {
  return useQuery({
    queryKey: qk.interactions(patientId),
    queryFn: () => summary.getInteractions(patientId),
    enabled: !!patientId,
  });
}

/* ---- platform (PENDING BACKEND) ---- */

export function useQueue(date: string, mine: boolean) {
  return useQuery({
    queryKey: qk.queue(date, mine),
    queryFn: () => platform.getQueue({ date, mine }),
    refetchInterval: (q) => (q.state.error ? false : 15_000),
  });
}

/* ---- admin ---- */

export function useAudit() {
  return useQuery({ queryKey: qk.audit, queryFn: () => admin.getRecentAudit(100) });
}

export function useUsers() {
  return useQuery({ queryKey: qk.users, queryFn: admin.listUsers });
}
