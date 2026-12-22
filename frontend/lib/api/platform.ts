/**
 * PENDING BACKEND: OPD platform endpoints (hospitals, visits, today's queue).
 *
 * The backend-platform work defines these in docs/api/platform.md; until it
 * lands, every function here is expected to fail with a 404 and the screens
 * render an explicit "waiting for the server feature" state. Shapes below are
 * the frontend's request for the contract, not data the app invents.
 */

import { apiJson } from "./client";

export type VisitStatus =
  | "waiting"
  | "registering"
  | "docs_pending"
  | "ready"
  | "with_doctor"
  | "done";

export interface QueueEntry {
  visit_id: string;
  token: string;
  patient_id: string;
  patient_name: string;
  age?: number | null;
  sex?: string | null;
  arrived_at: string;
  status: VisitStatus;
  department?: string | null;
  room?: string | null;
  doctor_name?: string | null;
  documents_total?: number;
  documents_unverified?: number;
  has_allergy?: boolean;
  has_critical?: boolean;
  reason?: string | null;
}

export interface QueueResponse {
  date: string;
  entries: QueueEntry[];
}

/** PENDING BACKEND: `GET /queue?date=YYYY-MM-DD[&mine=true]`. */
export function getQueue(params: { date: string; mine?: boolean }): Promise<QueueResponse> {
  const q = new URLSearchParams({ date: params.date });
  if (params.mine) q.set("mine", "true");
  return apiJson<QueueResponse>(`/queue?${q.toString()}`);
}

/** PENDING BACKEND: `POST /visits/{id}/call` marks the patient as with the doctor. */
export function callVisit(visitId: string): Promise<QueueEntry> {
  return apiJson<QueueEntry>(`/visits/${encodeURIComponent(visitId)}/call`, { method: "POST" });
}

/** PENDING BACKEND: `POST /visits` opens today's visit and issues a token. */
export function createVisit(body: {
  patient_id: string;
  department_id?: string;
  reason?: string;
}): Promise<QueueEntry> {
  return apiJson<QueueEntry>("/visits", { method: "POST", body });
}
