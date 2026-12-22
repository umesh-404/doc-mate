/**
 * OPD platform: facilities, departments, staff assignments, visits and
 * tokens, the department queue, CSV import, document processing and
 * clinical-item review. Shapes mirror backend/app/schemas/{hospital,visit}.py
 * and docs/api/platform.md exactly.
 */

import { apiJson } from "./client";
import type { Role } from "./types";

/* ---- facilities, departments, staff ---- */

export interface Facility {
  id: string;
  name: string;
  code: string;
  hfr_id: string | null;
  state: string | null;
  district: string | null;
  timezone: string;
  is_active: boolean;
  created_at: string;
}

export interface Department {
  id: string;
  facility_id: string;
  name: string;
  code: string;
  token_prefix: string | null;
  is_active: boolean;
}

export type RoleContext = "reception" | "doctor" | "nurse" | "records" | "admin";
export const ROLE_CONTEXTS: readonly RoleContext[] = ["reception", "doctor", "nurse", "records", "admin"];

export interface StaffAssignment {
  id: string;
  user_id: string;
  facility_id: string;
  department_id: string | null;
  role_context: RoleContext;
  is_active: boolean;
  created_at: string;
}

const enc = encodeURIComponent;

export function listFacilities(): Promise<Facility[]> {
  return apiJson<Facility[]>("/facilities");
}

export function createFacility(body: {
  name: string;
  code: string;
  hfr_id?: string | null;
  state?: string | null;
  district?: string | null;
  timezone?: string;
}): Promise<Facility> {
  return apiJson<Facility>("/facilities", { method: "POST", body });
}

export function updateFacility(
  id: string,
  body: Partial<Pick<Facility, "name" | "hfr_id" | "state" | "district" | "timezone" | "is_active">>,
): Promise<Facility> {
  return apiJson<Facility>(`/facilities/${enc(id)}`, { method: "PATCH", body });
}

export function listDepartments(facilityId: string, includeInactive = false): Promise<Department[]> {
  return apiJson<Department[]>(
    `/facilities/${enc(facilityId)}/departments${includeInactive ? "?include_inactive=true" : ""}`,
  );
}

export function createDepartment(
  facilityId: string,
  body: { name: string; code: string; token_prefix?: string | null },
): Promise<Department> {
  return apiJson<Department>(`/facilities/${enc(facilityId)}/departments`, { method: "POST", body });
}

export function updateDepartment(
  id: string,
  body: Partial<Pick<Department, "name" | "token_prefix" | "is_active">>,
): Promise<Department> {
  return apiJson<Department>(`/departments/${enc(id)}`, { method: "PATCH", body });
}

export function listAssignments(params: {
  userId?: string;
  facilityId?: string;
  includeInactive?: boolean;
} = {}): Promise<StaffAssignment[]> {
  const q = new URLSearchParams();
  if (params.userId) q.set("user_id", params.userId);
  if (params.facilityId) q.set("facility_id", params.facilityId);
  if (params.includeInactive) q.set("include_inactive", "true");
  const qs = q.toString();
  return apiJson<StaffAssignment[]>(`/staff-assignments${qs ? `?${qs}` : ""}`);
}

export function createAssignment(body: {
  user_id: string;
  facility_id: string;
  department_id: string | null;
  role_context: RoleContext;
}): Promise<StaffAssignment> {
  return apiJson<StaffAssignment>("/staff-assignments", { method: "POST", body });
}

export function deactivateAssignment(id: string): Promise<void> {
  return apiJson<void>(`/staff-assignments/${enc(id)}`, { method: "DELETE" });
}

/** Which assignment contexts make sense for a login role. */
export function contextsFor(role: Role): RoleContext[] {
  if (role === "doctor") return ["doctor", "nurse"];
  if (role === "admin") return ["admin", "records"];
  return ["reception", "records", "nurse"];
}

/* ---- duplicate check ---- */

export type DuplicateMatch = "exact_abha" | "exact_uhid" | "likely" | "possible";

export interface DuplicateCandidate {
  patient_id: string;
  facility_id: string | null;
  uhid: string | null;
  full_name: string;
  date_of_birth: string | null;
  age: number | null;
  phone_last4: string | null;
  match: DuplicateMatch;
  score: number;
  reasons: string[];
}

export interface DuplicateCheckResponse {
  candidates: DuplicateCandidate[];
  abha_registered_elsewhere: boolean;
}

export function duplicateCheck(body: {
  full_name?: string;
  date_of_birth?: string;
  age?: number;
  phone?: string;
  abha_id?: string;
  uhid?: string;
  facility_id?: string;
}): Promise<DuplicateCheckResponse> {
  return apiJson<DuplicateCheckResponse>("/patients/duplicate-check", { method: "POST", body });
}

/* ---- visits and tokens ---- */

export type VisitStatus = "waiting" | "called" | "in_consult" | "done" | "no_show" | "cancelled";
export const VISIT_STATUSES: readonly VisitStatus[] = ["waiting", "called", "in_consult", "done", "no_show", "cancelled"];
export const ACTIVE_STATUSES: readonly VisitStatus[] = ["waiting", "called", "in_consult"];
export type VisitSource = "walk_in" | "scan_share" | "import" | "appointment";

/** docs/api/platform.md "Statuses": allowed next statuses. */
export const TRANSITIONS: Record<VisitStatus, VisitStatus[]> = {
  waiting: ["called", "in_consult", "no_show", "cancelled"],
  called: ["waiting", "in_consult", "no_show", "cancelled"],
  in_consult: ["done"],
  no_show: ["waiting"],
  done: [],
  cancelled: [],
};

export function canTransition(from: VisitStatus, to: VisitStatus): boolean {
  return TRANSITIONS[from].includes(to);
}

export interface Visit {
  id: string;
  patient_id: string;
  facility_id: string;
  department_id: string;
  visit_date: string;
  token_number: number;
  token_label: string;
  status: VisitStatus;
  source: string;
  external_ref: string | null;
  complaint: string | null;
  assigned_doctor_id: string | null;
  encounter_id: string | null;
  manual_priority: number | null;
  priority_reason: string | null;
  cancel_reason: string | null;
  checked_in_at: string;
  called_at: string | null;
  consult_started_at: string | null;
  completed_at: string | null;
  no_show_at: string | null;
  cancelled_at: string | null;
}

/** A worklist row: the visit plus the patient's display fields. */
export interface WorklistItem extends Visit {
  patient_name: string | null;
  uhid: string | null;
  age: number | null;
  sex: string | null;
}

export interface QueueItem {
  visit_id: string;
  patient_id: string;
  patient_name: string | null;
  uhid: string | null;
  age: number | null;
  sex: string | null;
  token_number: number;
  token_label: string;
  status: VisitStatus;
  source: string;
  complaint: string | null;
  assigned_doctor_id: string | null;
  encounter_id: string | null;
  manual_priority: number | null;
  priority_reason: string | null;
  checked_in_at: string;
  called_at: string | null;
  consult_started_at: string | null;
  completed_at: string | null;
  suggested_rank: number | null;
  suggested_level: "emergency" | "urgent" | "routine" | null;
  suggestion_reason: string | null;
}

export interface QueuePage {
  department_id: string;
  date: string;
  order: "token" | "suggested";
  total: number;
  limit: number;
  offset: number;
  items: QueueItem[];
  disclaimer: string | null;
}

export function createVisit(body: {
  patient_id: string;
  department_id: string;
  complaint?: string | null;
  assigned_doctor_id?: string | null;
  source?: VisitSource;
  external_ref?: string | null;
}): Promise<Visit> {
  return apiJson<Visit>("/visits", { method: "POST", body });
}

export function getVisit(id: string): Promise<Visit> {
  return apiJson<Visit>(`/visits/${enc(id)}`);
}

export function setVisitStatus(id: string, body: { status: VisitStatus; reason?: string }): Promise<Visit> {
  return apiJson<Visit>(`/visits/${enc(id)}/status`, { method: "POST", body });
}

export function setVisitPriority(
  id: string,
  body: { manual_priority: number | null; reason?: string },
): Promise<Visit> {
  return apiJson<Visit>(`/visits/${enc(id)}/priority`, { method: "POST", body });
}

export function assignVisit(id: string, doctorId: string | null): Promise<Visit> {
  return apiJson<Visit>(`/visits/${enc(id)}/assign`, { method: "POST", body: { doctor_id: doctorId } });
}

export function getWorklist(params: { date?: string; includeFinished?: boolean } = {}): Promise<WorklistItem[]> {
  const q = new URLSearchParams({ include_unassigned: "true" });
  // The API takes an ISO date; omitted means today in the facility's time zone.
  if (params.date && params.date !== "today") q.set("date", params.date);
  if (params.includeFinished) q.set("include_finished", "true");
  return apiJson<WorklistItem[]>(`/visits/worklist?${q.toString()}`);
}

export function getDepartmentQueue(
  departmentId: string,
  params: { date?: string; status?: VisitStatus[]; order?: "token" | "suggested"; limit?: number; offset?: number } = {},
): Promise<QueuePage> {
  const q = new URLSearchParams();
  // The API takes an ISO date; omitted means today in the facility's time zone.
  if (params.date && params.date !== "today") q.set("date", params.date);
  for (const s of params.status ?? []) q.append("status", s);
  q.set("order", params.order ?? "token");
  q.set("limit", String(params.limit ?? 200));
  q.set("offset", String(params.offset ?? 0));
  return apiJson<QueuePage>(`/departments/${enc(departmentId)}/queue?${q.toString()}`);
}

export interface ImportResult {
  dry_run: boolean;
  created: number;
  tokens: string[];
  errors: { row: number; code: string; message: string }[];
}

export function importVisits(departmentId: string, file: File, dryRun: boolean): Promise<ImportResult> {
  const form = new FormData();
  form.set("file", file, file.name);
  return apiJson<ImportResult>(
    `/departments/${enc(departmentId)}/visits/import?dry_run=${dryRun ? "true" : "false"}`,
    { method: "POST", body: form },
  );
}

/* ---- document processing ---- */

export interface ProcessingStatus {
  document_id: string;
  patient_id: string;
  status: string;
  attempts: number;
  last_job_id: number | null;
  error: string | null;
  processing_started_at: string | null;
  processed_at: string | null;
  updated_at: string | null;
}

export function getProcessing(documentId: string): Promise<ProcessingStatus> {
  return apiJson<ProcessingStatus>(`/documents/${enc(documentId)}/processing`);
}

export function listJobDocuments(params: { status?: string; limit?: number; offset?: number } = {}): Promise<{
  total: number;
  items: ProcessingStatus[];
}> {
  const q = new URLSearchParams({ status: params.status ?? "failed" });
  q.set("limit", String(params.limit ?? 50));
  q.set("offset", String(params.offset ?? 0));
  return apiJson(`/jobs/documents?${q.toString()}`);
}

export function reprocessDocument(documentId: string, force = false): Promise<unknown> {
  return apiJson(`/documents/${enc(documentId)}/reprocess?force=${force ? "true" : "false"}`, { method: "POST" });
}
