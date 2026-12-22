/**
 * Response and request shapes, mirroring backend/app/schemas exactly
 * (snake_case as the API returns it). Fields the backend does not send today
 * are not invented here; optional fields are optional because the backend
 * declares them optional or because older summaries omit them.
 */

/* ---- Auth (contract: httpOnly cookie session) ---- */

export type Role = "reception" | "doctor" | "admin";

export interface SessionUser {
  id: string;
  email: string;
  full_name: string | null;
  role: Role;
  /** Contract fields; absent on the current backend, treated as false. */
  must_change_password?: boolean;
  mfa_enabled?: boolean;
}

/* ---- Patients (schemas/patient.py) ---- */

export type Sex = "M" | "F" | "O";

export interface Patient {
  id: string;
  full_name: string;
  age?: number | null;
  sex?: string | null;
  abha_id?: string | null;
  phone?: string | null;
  preferred_language: string;
  gender?: string | null;
  date_of_birth?: string | null;
  demographics?: Record<string, unknown> | null;
  created_at: string;
  updated_at?: string;
}

export interface NewPatient {
  full_name: string;
  age?: number;
  sex?: Sex;
  abha_id?: string;
  phone?: string;
  preferred_language?: string;
  date_of_birth?: string;
}

/* ---- Documents (schemas/document.py, db/models.py enums) ---- */

export type DocumentStatus = "uploaded" | "processing" | "extracted" | "verified" | "failed";
export const IN_FLIGHT_STATUSES: readonly DocumentStatus[] = ["uploaded", "processing"];

export const DOCUMENT_TYPES = [
  "prescription",
  "lab_report",
  "discharge_summary",
  "scan_film",
  "typed_note",
  "other",
] as const;
export type DocumentType = (typeof DOCUMENT_TYPES)[number];

export interface DocumentRead {
  id: string;
  patient_id: string;
  doc_type: DocumentType;
  filename: string | null;
  status: DocumentStatus;
  confidence?: number | null;
  created_at: string;
}

export type ClinicalKind = "observation" | "medication" | "allergy" | "condition" | "procedure";

export interface ClinicalItem {
  id: string;
  kind: ClinicalKind;
  label: string;
  value?: string | null;
  unit?: string | null;
  date?: string | null;
  confidence?: number | null;
  verified: boolean;
  source_document_id: string;
}

export interface DocumentDetail extends DocumentRead {
  extracted_text?: string | null;
  error?: string | null;
  items: ClinicalItem[];
}

/* ---- Summary (schemas/summary.py) ---- */

export type SectionKey =
  | "complaint"
  | "problems"
  | "allergies"
  | "medications"
  | "labs"
  | "encounters"
  | "flags";

export interface Citation {
  document_id: string;
  label: string;
}

export interface SummaryItem {
  text: string;
  severity?: "high" | "med" | "low" | null;
  trend?: "up" | "down" | "flat" | null;
  confidence?: number | null;
  verified?: boolean | null;
  citations: Citation[];
  grounded?: boolean;
  grounding_note?: string | null;
}

export interface SummarySection {
  key: SectionKey;
  title: string;
  items: SummaryItem[];
}

export interface Grounding {
  score: number;
  method: string;
  unsupported_count: number;
}

export type AlertLevel = "critical" | "warning" | "info";
export type AlertKind = "allergy" | "interaction" | "abnormal_lab" | "missing_data";

export interface SummaryAlert {
  level: AlertLevel;
  kind: AlertKind;
  text: string;
  citations: Citation[];
}

export interface Summary {
  id: string;
  patient_id: string;
  language: string;
  generated_at: string;
  sections: SummarySection[];
  grounding?: Grounding;
  alerts?: SummaryAlert[];
}

export interface SummaryGenerateResponse {
  status: "generating" | "ready";
  summary_id?: string | null;
}

export interface PlainSummary {
  language: string;
  text: string;
}

/* ---- Safety (api/safety.py) ---- */

export interface DrugInteraction {
  drug_a: string;
  drug_b: string;
  severity: "contraindicated" | "major" | "moderate" | "minor";
  description: string;
  source: string;
}

export interface AllergyConflict {
  medication: string;
  allergen: string;
  note: string;
  source: string;
}

export interface InteractionReport {
  checked_at: string;
  medications: { name: string; rxcui?: string | null }[];
  interactions: DrugInteraction[];
  allergy_conflicts: AllergyConflict[];
}

/* ---- Governance (schemas/governance.py) ---- */

export interface AuditEntry {
  id: string;
  at: string;
  actor_user_id?: string | null;
  actor_name?: string | null;
  actor_role?: string | null;
  action: string;
  resource_type?: string | null;
  resource_id?: string | null;
  break_glass: boolean;
  reason?: string | null;
}
