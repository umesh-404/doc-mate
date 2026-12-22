import { apiFetch, apiJson, toApiError } from "./client";
import type { NewPatient, Observation, Patient } from "./types";

export const PATIENT_PAGE_SIZE = 25;

export interface PatientPage {
  rows: Patient[];
  /** From `X-Total-Count`; null when the server does not send it. */
  total: number | null;
  hasNext: boolean;
}

/**
 * `GET /patients?q=&limit=&offset=`. The body stays a bare list; the total is
 * in the `X-Total-Count` header (CONTRACTS-W2). `q` matches the name
 * (substring) or an exact UHID, phone or ABHA, within the caller's facilities.
 * Without the header, one extra row tells whether a next page exists.
 */
export async function listPatients(page: number, q = "", pageSize = PATIENT_PAGE_SIZE): Promise<PatientPage> {
  const params = new URLSearchParams({ limit: String(pageSize + 1), offset: String(page * pageSize) });
  if (q.trim()) params.set("q", q.trim());
  const res = await apiFetch(`/patients?${params.toString()}`);
  if (!res.ok) throw await toApiError(res);
  const rows = (await res.json()) as Patient[];
  const header = res.headers.get("X-Total-Count");
  const total = header !== null && /^\d+$/.test(header) ? Number(header) : null;
  return {
    rows: rows.slice(0, pageSize),
    total,
    hasNext: total !== null ? (page + 1) * pageSize < total : rows.length > pageSize,
  };
}

export function getPatient(id: string): Promise<Patient> {
  return apiJson<Patient>(`/patients/${encodeURIComponent(id)}`);
}

export function createPatient(body: NewPatient): Promise<Patient> {
  return apiJson<Patient>("/patients", { method: "POST", body });
}

/**
 * `GET /patients/{id}/observations?limit=200`: kind=observation only, never
 * rejected items, unverified included with `verified: false`. Sorted by label
 * then effective date (CONTRACTS-W2).
 */
export function getObservations(patientId: string, label?: string): Promise<Observation[]> {
  const q = new URLSearchParams({ limit: "200" });
  if (label) q.set("label", label);
  return apiJson<Observation[]>(`/patients/${encodeURIComponent(patientId)}/observations?${q.toString()}`);
}
