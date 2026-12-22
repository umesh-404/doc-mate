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
  must_change_password?: boolean;
  mfa_enabled?: boolean;
  /** The role requires TOTP; enrolment is forced while mfa_enabled is false. */
  mfa_required?: boolean;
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
  /** Hospital UHID/MRN, generated from the facility code when omitted. */
  uhid?: string | null;
  facility_id?: string | null;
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
  uhid?: string;
  /** Required only when the caller is assigned to more than one facility. */
  facility_id?: string;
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

export type ReviewStatus = "pending" | "verified" | "edited" | "rejected";

/** `ClinicalItem.data` keys (CONTRACTS-W2). All optional; readers tolerate absence. */
export interface ReferenceRange {
  low: number | null;
  high: number | null;
  text: string | null;
  /** "report": printed on the document. "typical": supplied by the lab-defaults table. */
  source: "report" | "typical";
}
export type ObservationFlag = "H" | "L" | "N" | "A";
export interface ItemCitation {
  page: number | null;
  /** [x0, y0, x1, y1], normalised 0..1. */
  bbox: [number, number, number, number] | null;
  quote: string | null;
}
export interface ClinicalItemData {
  value_num?: number | null;
  reference_range?: ReferenceRange | null;
  flag?: ObservationFlag | null;
  citation?: ItemCitation | null;
  ocr?: { engines?: string[]; agreement?: "agree" | "disagree" | "single"; alternatives?: string[] } | null;
  formulary?: { matched?: boolean; name?: string | null; high_alert?: boolean; source?: string } | null;
  extraction_model?: string;
  extraction_version?: string;
}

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
  review_status?: ReviewStatus;
  verified_by_user_id?: string | null;
  verified_at?: string | null;
  review_reason?: string | null;
  original_values?: Record<string, unknown> | null;
  /** Present once the extraction layer writes it (ClinicalItem.data). */
  data?: ClinicalItemData | null;
}

export interface DocumentDetail extends DocumentRead {
  extracted_text?: string | null;
  error?: string | null;
  items: ClinicalItem[];
  processing_attempts?: number;
  processed_at?: string | null;
}

/** `GET /patients/{id}/observations` row (CONTRACTS-W2). */
export interface Observation {
  id: string;
  label: string;
  value: string | null;
  value_num: number | null;
  unit: string | null;
  effective_date: string | null;
  reference_range: ReferenceRange | null;
  flag: ObservationFlag | null;
  verified: boolean;
  review_status: ReviewStatus;
  confidence: number | null;
  source_document_id: string;
  citation: ItemCitation | null;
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
  /** Where on the document, when the cited item carries it (1-based page). */
  page?: number | null;
  /** Normalised [x0, y0, x1, y1], 0..1. */
  bbox?: [number, number, number, number] | null;
  /** Short verbatim text from the source (at most 200 characters). */
  quote?: string | null;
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
  is_stale?: boolean | null;
  unverified_item_count?: number;
  covered_document_ids?: string[];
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
