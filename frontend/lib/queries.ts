"use client";

/**
 * TanStack Query hooks over lib/api/*. Query keys hold ids and literals only
 * (never names or clinical values), because they are stored in clear as the
 * offline cache's index.
 */

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import * as admin from "@/lib/api/admin";
import * as compliance from "@/lib/api/compliance";
import { ApiError } from "@/lib/api/client";
import * as docs from "@/lib/api/documents";
import * as patients from "@/lib/api/patients";
import * as platform from "@/lib/api/platform";
import * as summary from "@/lib/api/summary";
import type { RejectReason } from "@/lib/api/documents";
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
  patients: (page: number, q: string) => ["patients", page, q] as const,
  patient: (id: string) => ["patient", id] as const,
  documents: (patientId: string) => ["documents", patientId] as const,
  document: (id: string) => ["document", id] as const,
  observations: (patientId: string) => ["observations", patientId] as const,
  summary: (patientId: string) => ["summary", patientId] as const,
  translated: (patientId: string, lang: string) => ["summary", patientId, "translated", lang] as const,
  plain: (patientId: string, lang: string) => ["summary", patientId, "plain", lang] as const,
  interactions: (patientId: string) => ["interactions", patientId] as const,
  queue: (departmentId: string, date: string) => ["queue", departmentId, date] as const,
  worklist: (date: string) => ["worklist", date] as const,
  processing: (documentId: string) => ["processing", documentId] as const,
  facilities: ["facilities"] as const,
  departments: (facilityId: string, all: boolean) => ["departments", facilityId, all] as const,
  assignments: (userId: string | null) => ["assignments", userId ?? "mine"] as const,
  audit: ["audit"] as const,
  auditVerify: ["audit-verify"] as const,
  users: ["users"] as const,
  feedbackStats: (since: string) => ["feedback-stats", since] as const,
  dataRequests: (status: string, kind: string, overdue: boolean) => ["data-requests", status, kind, overdue] as const,
  dataRequest: (id: string) => ["data-request", id] as const,
  patientRequests: (patientId: string) => ["data-requests", "patient", patientId] as const,
  incidents: ["incidents"] as const,
  incident: (id: string) => ["incident", id] as const,
  notificationsDue: ["incidents", "due"] as const,
  incidentMeta: ["incidents", "meta"] as const,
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

export function usePatients(page: number, q = "") {
  return useQuery({
    queryKey: qk.patients(page, q),
    queryFn: () => patients.listPatients(page, q),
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
 * Used for the allergy chip and the verification counts; lab trends come
 * from `useObservations` instead. Bounded to the 30 most recent documents.
 */
export function usePatientItems(patientId: string, documents: DocumentRead[] | undefined) {
  const readable = (documents ?? [])
    .filter((d) => d.status === "extracted" || d.status === "verified")
    .slice(0, 30);
  return useQuery({
    queryKey: ["items", patientId, readable.map((d) => `${d.id}:${d.status}`).join(",")],
    queryFn: async () => {
      const details = await Promise.all(readable.map((d) => docs.getDocument(d.id)));
      return details.flatMap((d) => d.items) as ClinicalItem[];
    },
    enabled: !!patientId && documents !== undefined,
  });
}

/** `GET /patients/{id}/observations`: structured results for trends. */
export function useObservations(patientId: string) {
  return useQuery({
    queryKey: qk.observations(patientId),
    queryFn: () => patients.getObservations(patientId),
    enabled: !!patientId,
    retry: (count, err) => !(err instanceof ApiError && err.status < 500) && count < 2,
  });
}

/** Per-document processing state; polled while the job is in flight. */
export function useProcessing(documentId: string, enabled: boolean) {
  return useQuery({
    queryKey: qk.processing(documentId),
    queryFn: () => platform.getProcessing(documentId),
    enabled,
    refetchInterval: (q) => {
      const st = q.state.data?.status;
      return st === "uploaded" || st === "processing" ? 3000 : false;
    },
  });
}

export function useReprocess(patientId: string) {
  const qc = useQueryClient();
  return useMutation<unknown, ApiError, { documentId: string; force?: boolean }>({
    mutationFn: ({ documentId, force }) => platform.reprocessDocument(documentId, force),
    onSuccess: (_d, v) => {
      void qc.invalidateQueries({ queryKey: qk.documents(patientId) });
      void qc.invalidateQueries({ queryKey: qk.processing(v.documentId) });
      void qc.invalidateQueries({ queryKey: qk.document(v.documentId) });
    },
  });
}

export function useUploadDocument(patientId: string) {
  const qc = useQueryClient();
  return useMutation<
    WriteResult<DocumentRead>,
    ApiError,
    { file: File; docType: DocumentType; onProgress?: (loaded: number, total: number) => void }
  >({
    mutationFn: ({ file, docType, onProgress }) =>
      writeOrQueue(
        () =>
          docs.uploadDocumentWithProgress(
            { patientId, file, filename: file.name, docType },
            onProgress ?? (() => {}),
          ),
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
      void qc.invalidateQueries({ queryKey: qk.summary(document.patient_id) });
    },
  });
}

function useItemInvalidation(documentId: string) {
  const qc = useQueryClient();
  return (patientId?: string) => {
    void qc.invalidateQueries({ queryKey: qk.document(documentId) });
    if (patientId) {
      void qc.invalidateQueries({ queryKey: qk.documents(patientId) });
      void qc.invalidateQueries({ queryKey: qk.observations(patientId) });
      void qc.invalidateQueries({ queryKey: ["items", patientId] });
      void qc.invalidateQueries({ queryKey: qk.summary(patientId) });
    }
  };
}

export type ItemCorrection = {
  label?: string;
  value?: string | null;
  unit?: string | null;
  effective_date?: string | null;
  reason: string;
};

export function useCorrectItem(documentId: string, patientId: string) {
  const invalidate = useItemInvalidation(documentId);
  return useMutation<ClinicalItem, ApiError, { itemId: string; body: ItemCorrection }>({
    mutationFn: ({ itemId, body }) => docs.correctItem(itemId, body),
    onSuccess: () => invalidate(patientId),
  });
}

/** Reject reasons are stored as text; the chosen code leads, the note follows. */
export function rejectReasonText(reason: RejectReason, note?: string): string {
  return note?.trim() ? `${reason}: ${note.trim()}` : reason;
}

export function useRejectItem(documentId: string, patientId: string) {
  const invalidate = useItemInvalidation(documentId);
  return useMutation<ClinicalItem, ApiError, { itemId: string; reason: RejectReason; note?: string }>({
    mutationFn: ({ itemId, reason, note }) => docs.rejectItem(itemId, rejectReasonText(reason, note)),
    onSuccess: () => invalidate(patientId),
  });
}

export function useResetItem(documentId: string, patientId: string) {
  const invalidate = useItemInvalidation(documentId);
  return useMutation<ClinicalItem, ApiError, string>({
    mutationFn: (itemId) => docs.resetItem(itemId),
    onSuccess: () => invalidate(patientId),
  });
}

/* ---- summary ---- */

export function useSummary(patientId: string, polling: boolean) {
  return useQuery({
    queryKey: qk.summary(patientId),
    queryFn: () => summary.getSummary(patientId),
    enabled: !!patientId,
    refetchInterval: polling ? 3000 : false,
    // is_stale is computed on read: a verification made at another desk
    // shows up when the doctor comes back to this tab.
    refetchOnWindowFocus: true,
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

/* ---- summary feedback ---- */

export function useSummaryFeedback(summaryId: string | undefined) {
  return useMutation<
    { id: string; created_at: string },
    ApiError,
    { section_key: string; item_index: number | null; kind: summary.FeedbackKind; note: string | null }
  >({
    mutationFn: (body) => {
      if (!summaryId) throw new ApiError(0, "no_summary", "no summary");
      return summary.sendSummaryFeedback(summaryId, body);
    },
  });
}

/* ---- platform ---- */

export function useFacilities(enabled = true) {
  return useQuery({ queryKey: qk.facilities, queryFn: platform.listFacilities, enabled, staleTime: 5 * 60_000 });
}

export function useDepartments(facilityId: string | null, includeInactive = false) {
  return useQuery({
    queryKey: qk.departments(facilityId ?? "", includeInactive),
    queryFn: () => platform.listDepartments(facilityId as string, includeInactive),
    enabled: !!facilityId,
    staleTime: 5 * 60_000,
  });
}

export function useAssignments(userId: string | null, enabled = true) {
  return useQuery({
    queryKey: qk.assignments(userId),
    queryFn: () => platform.listAssignments({ userId: userId ?? undefined, includeInactive: Boolean(userId) }),
    enabled,
    staleTime: 60_000,
  });
}

/** Today's department queue in token order. Positions are stable. */
export function useDepartmentQueue(departmentId: string | null, date: string) {
  return useQuery({
    queryKey: qk.queue(departmentId ?? "", date),
    queryFn: () => platform.getDepartmentQueue(departmentId as string, { date }),
    enabled: !!departmentId,
    refetchInterval: (q) => (q.state.error ? 60_000 : 15_000),
    placeholderData: (prev) => prev,
  });
}

export function useWorklist(date: string) {
  return useQuery({
    queryKey: qk.worklist(date),
    queryFn: () => platform.getWorklist({ date, includeFinished: true }),
    refetchInterval: (q) => (q.state.error ? 60_000 : 15_000),
  });
}

export function useCreateVisit() {
  const qc = useQueryClient();
  return useMutation<platform.Visit, ApiError, Parameters<typeof platform.createVisit>[0]>({
    mutationFn: platform.createVisit,
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["queue"] });
      void qc.invalidateQueries({ queryKey: ["worklist"] });
    },
  });
}

export function useVisitStatus() {
  const qc = useQueryClient();
  return useMutation<platform.Visit, ApiError, { visitId: string; status: platform.VisitStatus; reason?: string }>({
    mutationFn: ({ visitId, status, reason }) => platform.setVisitStatus(visitId, { status, reason }),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["queue"] });
      void qc.invalidateQueries({ queryKey: ["worklist"] });
    },
  });
}

/* ---- admin ---- */

export function useAudit() {
  return useQuery({ queryKey: qk.audit, queryFn: () => admin.getRecentAudit(100) });
}

export function useUsers() {
  return useQuery({ queryKey: qk.users, queryFn: admin.listUsers });
}

export function useFeedbackStats(since: string) {
  return useQuery({ queryKey: qk.feedbackStats(since), queryFn: () => admin.getFeedbackStats(since || undefined) });
}

/** Run on demand only (the check reads the whole log). */
export function useAuditVerify() {
  return useQuery({ queryKey: qk.auditVerify, queryFn: admin.verifyAuditChain, enabled: false, retry: false, gcTime: 0 });
}

/* ---- data-principal requests and incidents (docs/api/compliance.md) ---- */

export function useDataRequests(filter: compliance.RequestFilter) {
  return useQuery({
    queryKey: qk.dataRequests(filter.status ?? "all", filter.kind ?? "all", Boolean(filter.overdue)),
    queryFn: () => compliance.listDataRequests(filter),
  });
}

export function useDataRequest(id: string | null) {
  return useQuery({ queryKey: qk.dataRequest(id ?? ""), queryFn: () => compliance.getDataRequest(id!), enabled: Boolean(id) });
}

export function usePatientRequests(patientId: string) {
  return useQuery({ queryKey: qk.patientRequests(patientId), queryFn: () => compliance.listPatientRequests(patientId) });
}

export function useCreateDataRequest(patientId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: compliance.DataRequestCreate) => compliance.createDataRequest(patientId, body),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["data-requests"] }),
  });
}

export function useTransitionRequest(id: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: compliance.Transition) => compliance.transitionRequest(id, body),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["data-requests"] });
      void qc.invalidateQueries({ queryKey: qk.dataRequest(id) });
    },
  });
}

export function useRequestNote(id: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (note: string) => compliance.addRequestNote(id, note),
    onSuccess: (data) => qc.setQueryData(qk.dataRequest(id), data),
  });
}

export function useIncidents() {
  return useQuery({ queryKey: qk.incidents, queryFn: compliance.listIncidents });
}

/** The 6-hour clock is short: refresh the due list every minute. */
export function useNotificationsDue() {
  return useQuery({ queryKey: qk.notificationsDue, queryFn: compliance.getNotificationsDue, refetchInterval: 60_000 });
}

export function useIncidentMeta() {
  return useQuery({ queryKey: qk.incidentMeta, queryFn: compliance.getIncidentMeta, staleTime: Infinity });
}

export function useIncident(id: string | null) {
  return useQuery({ queryKey: qk.incident(id ?? ""), queryFn: () => compliance.getIncident(id!), enabled: Boolean(id) });
}

export function useCreateIncident() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: compliance.createIncident,
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["incidents"] }),
  });
}

export function useUpdateIncident(id: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: compliance.IncidentUpdate) => compliance.updateIncident(id, body),
    onSuccess: (data) => {
      qc.setQueryData(qk.incident(id), data);
      void qc.invalidateQueries({ queryKey: ["incidents"] });
    },
  });
}
