import { API_BASE, apiJson } from "./client";

/* Shapes from backend/app/schemas/compliance.py (docs/api/compliance.md). */

const enc = encodeURIComponent;

export const REQUEST_KINDS = ["access", "correction", "erasure", "grievance", "nomination"] as const;
export type RequestKind = (typeof REQUEST_KINDS)[number];
export type RequestStatus = "received" | "in_review" | "fulfilled" | "rejected";
export const VERIFICATION_METHODS = [
  "photo_id_in_person",
  "abha_otp",
  "registered_phone_otp",
  "guardian_with_id",
  "nominee_with_proof",
  "other",
] as const;
export type VerificationMethod = (typeof VERIFICATION_METHODS)[number];
export const RELATIONSHIPS = ["self", "parent", "guardian", "nominee", "other"] as const;
export type Relationship = (typeof RELATIONSHIPS)[number];

export interface Nominee {
  name: string;
  relationship: string;
  contact?: string | null;
}

export interface DataRequestCreate {
  kind: RequestKind;
  verification_method: VerificationMethod;
  requester_relationship: Relationship;
  requester_name?: string | null;
  requester_contact?: string | null;
  details?: string | null;
  nominee?: Nominee | null;
}

export interface DataRequestEvent {
  at: string;
  actor_user_id?: string | null;
  actor_role?: string | null;
  event: string;
  from_status?: string | null;
  to_status?: string | null;
  note?: string | null;
}

export interface DataRequest {
  id: string;
  patient_id: string | null;
  patient_ref: string;
  facility_id: string | null;
  patient_name: string | null;
  patient_uhid: string | null;
  kind: RequestKind;
  status: RequestStatus;
  requester_relationship: Relationship;
  requester_name: string | null;
  requester_contact: string | null;
  verification_method: VerificationMethod;
  details: string | null;
  payload: { nominee?: Nominee; corrections?: { item_id?: string | null; field?: string; requested_value?: string | null }[] } | null;
  received_at: string;
  due_at: string;
  due_basis: "dpdp_rule_14_3" | "hospital_policy" | string;
  overdue: boolean;
  closed_at: string | null;
  resolution: string | null;
  linked_item_ids: string[] | null;
  patient_restricted: boolean;
  retention_until: string | null;
  created_at: string;
}

export interface DataRequestDetail extends DataRequest {
  events: DataRequestEvent[];
}

export interface DataRequestList {
  total: number;
  items: DataRequest[];
}

export interface Transition {
  to_status: "in_review" | "fulfilled" | "rejected";
  note?: string | null;
  corrected_item_ids?: string[];
  legal_hold?: boolean;
}

export interface TransitionResult {
  request: DataRequest;
  result: Record<string, unknown>;
}

export type RequestFilter = { status?: RequestStatus | "open"; kind?: RequestKind; overdue?: boolean };

export function createDataRequest(patientId: string, body: DataRequestCreate): Promise<DataRequest> {
  return apiJson<DataRequest>(`/patients/${enc(patientId)}/data-requests`, { method: "POST", body });
}

export function listPatientRequests(patientId: string): Promise<DataRequest[]> {
  return apiJson<DataRequest[]>(`/patients/${enc(patientId)}/data-requests`);
}

export async function listDataRequests(filter: RequestFilter = {}): Promise<DataRequestList> {
  const q = new URLSearchParams({ limit: "200" });
  if (filter.status && filter.status !== "open") q.set("status", filter.status);
  if (filter.kind) q.set("kind", filter.kind);
  if (filter.overdue) q.set("overdue", "true");
  const list = await apiJson<DataRequestList>(`/data-requests?${q.toString()}`);
  if (filter.status !== "open") return list;
  // "Open" is the work queue: received and in review, soonest due first.
  const items = list.items.filter((r) => r.status === "received" || r.status === "in_review");
  return { total: items.length, items };
}

export function getDataRequest(id: string): Promise<DataRequestDetail> {
  return apiJson<DataRequestDetail>(`/data-requests/${enc(id)}`);
}

export function transitionRequest(id: string, body: Transition): Promise<TransitionResult> {
  return apiJson<TransitionResult>(`/data-requests/${enc(id)}/transition`, { method: "POST", body });
}

export function addRequestNote(id: string, note: string): Promise<DataRequestDetail> {
  return apiJson<DataRequestDetail>(`/data-requests/${enc(id)}/notes`, { method: "POST", body: { note } });
}

/** Same-origin URLs: the session cookie authorises them; opened in a new tab. */
export function exportHtmlUrl(id: string): string {
  return `${API_BASE}/data-requests/${enc(id)}/export.html`;
}
export function exportJsonUrl(id: string): string {
  return `${API_BASE}/data-requests/${enc(id)}/export`;
}

/* ---- incidents ---- */

export type Severity = "low" | "medium" | "high" | "critical";
export type IncidentStatus = "open" | "contained" | "closed";
export type ObligationCode = "cert_in_report" | "board_intimation" | "board_detailed_report" | "principal_notification";

export interface Obligation {
  obligation: ObligationCode;
  authority: string;
  due_at: string | null;
  due_rule: string;
  done_at: string | null;
  done: boolean;
  overdue: boolean;
  late: boolean;
}

export interface Incident {
  id: string;
  facility_id: string | null;
  title: string;
  description: string | null;
  category: string;
  severity: Severity;
  status: IncidentStatus;
  detected_at: string;
  occurred_at: string | null;
  personal_data_breach: boolean;
  affected_principals_estimate: number | null;
  data_categories: string[] | null;
  cert_in_due_at: string;
  cert_in_reported_at: string | null;
  cert_in_reference: string | null;
  board_intimated_at: string | null;
  board_report_due_at: string | null;
  board_report_at: string | null;
  board_reference: string | null;
  principals_notified_at: string | null;
  principals_notified_count: number | null;
  principals_channel: string | null;
  contained_at: string | null;
  closed_at: string | null;
  obligations: Obligation[];
}

export interface IncidentDetail extends Incident {
  events: { at: string; actor_user_id?: string | null; event: string; note?: string | null }[];
}

export interface NotificationDue extends Obligation {
  incident_id: string;
  title: string;
  severity: Severity;
  seconds_left: number | null;
}

export interface IncidentMeta {
  categories: string[];
  cert_in_hours: number;
  board_report_hours: number;
}

export interface IncidentCreate {
  title: string;
  description?: string | null;
  category: string;
  severity: Severity;
  detected_at?: string | null;
  personal_data_breach: boolean;
  affected_principals_estimate?: number | null;
}

export type IncidentUpdate = Partial<{
  status: IncidentStatus;
  cert_in_reported_at: string;
  cert_in_reference: string;
  board_intimated_at: string;
  board_report_at: string;
  board_reference: string;
  principals_notified_at: string;
  principals_notified_count: number;
  note: string;
}>;

export function getIncidentMeta(): Promise<IncidentMeta> {
  return apiJson<IncidentMeta>("/incidents/meta");
}
export function listIncidents(): Promise<Incident[]> {
  return apiJson<Incident[]>("/incidents");
}
export function getNotificationsDue(): Promise<NotificationDue[]> {
  return apiJson<NotificationDue[]>("/incidents/notifications-due");
}
export function getIncident(id: string): Promise<IncidentDetail> {
  return apiJson<IncidentDetail>(`/incidents/${enc(id)}`);
}
export function createIncident(body: IncidentCreate): Promise<Incident> {
  return apiJson<Incident>("/incidents", { method: "POST", body });
}
export function updateIncident(id: string, body: IncidentUpdate): Promise<IncidentDetail> {
  return apiJson<IncidentDetail>(`/incidents/${enc(id)}`, { method: "PATCH", body });
}

/** Which field records each obligation as done. */
export const OBLIGATION_FIELD: Record<ObligationCode, { at: keyof IncidentUpdate; ref?: keyof IncidentUpdate }> = {
  cert_in_report: { at: "cert_in_reported_at", ref: "cert_in_reference" },
  board_intimation: { at: "board_intimated_at", ref: "board_reference" },
  board_detailed_report: { at: "board_report_at", ref: "board_reference" },
  principal_notification: { at: "principals_notified_at" },
};
