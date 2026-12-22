import { apiJson } from "./client";
import type { NewPatient, Patient } from "./types";

export const PATIENT_PAGE_SIZE = 25;

/**
 * GET /patients?limit&offset. The backend returns a bare list without a
 * total, so the caller asks for one extra row to know whether a next page
 * exists.
 */
export async function listPatients(page: number, pageSize = PATIENT_PAGE_SIZE) {
  const rows = await apiJson<Patient[]>(
    `/patients?limit=${pageSize + 1}&offset=${page * pageSize}`,
  );
  return { rows: rows.slice(0, pageSize), hasNext: rows.length > pageSize };
}

export function getPatient(id: string): Promise<Patient> {
  return apiJson<Patient>(`/patients/${encodeURIComponent(id)}`);
}

export function createPatient(body: NewPatient): Promise<Patient> {
  return apiJson<Patient>("/patients", { method: "POST", body });
}
