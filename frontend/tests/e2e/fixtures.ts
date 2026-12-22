/** Test fixtures for the mocked API. Used only by Playwright tests. */

export const users = {
  doctor: { id: "u-doc", email: "a.rao@hospital.test", full_name: "Dr. Anitha Rao", role: "doctor", must_change_password: false, mfa_enabled: true },
  reception: { id: "u-rec", email: "s.kumar@hospital.test", full_name: "Suresh Kumar", role: "reception", must_change_password: false, mfa_enabled: false },
  admin: { id: "u-adm", email: "it@hospital.test", full_name: "IT Admin", role: "admin", must_change_password: false, mfa_enabled: true },
} as const;

export const patients = [
  { id: "4f2a91c0-1b2c-4d5e-8f90-1a2b3c4d5e6f", full_name: "Lakshmi Narayanan", age: 54, sex: "F", phone: "9840012345", abha_id: "91234567890123", preferred_language: "ta", created_at: "2026-11-02T09:14:00Z" },
  { id: "7c1d22aa-0000-4000-8000-000000000002", full_name: "Ramesh Gupta", age: 61, sex: "M", phone: "9811022334", abha_id: null, preferred_language: "hi", created_at: "2026-11-18T10:02:00Z" },
  { id: "9e8f7a6b-0000-4000-8000-000000000003", full_name: "Venkata Subbaiah", age: 47, sex: "M", phone: null, abha_id: null, preferred_language: "te", created_at: "2026-12-01T08:40:00Z" },
  { id: "1a2b3c4d-0000-4000-8000-000000000004", full_name: "Fatima Sheikh", age: 33, sex: "F", phone: "9920011223", abha_id: null, preferred_language: "en", created_at: "2026-12-20T11:30:00Z" },
];

const P = patients[0]!.id;

export const documents = [
  { id: "d-lab-dec", patient_id: P, doc_type: "lab_report", filename: "srl-dec-2026.pdf", status: "extracted", confidence: 0.91, created_at: "2026-12-05T08:00:00Z" },
  { id: "d-rx-oct", patient_id: P, doc_type: "prescription", filename: "rx-oct.jpg", status: "verified", confidence: 0.95, created_at: "2026-10-14T09:30:00Z" },
  { id: "d-lab-jun", patient_id: P, doc_type: "lab_report", filename: "lab-jun-2026.pdf", status: "verified", confidence: 0.94, created_at: "2026-06-13T07:45:00Z" },
];

export const items: Record<string, unknown[]> = {
  "d-lab-dec": [
    { id: "i1", kind: "observation", label: "HbA1c", value: "8.2", unit: "%", date: "2026-12-04", confidence: 0.96, verified: false, source_document_id: "d-lab-dec" },
    { id: "i2", kind: "observation", label: "Creatinine", value: "1.3", unit: "mg/dL", date: "2026-12-04", confidence: 0.74, verified: false, source_document_id: "d-lab-dec" },
    { id: "i3", kind: "observation", label: "BP", value: "150/94", unit: "mmHg", date: "2026-12-04", confidence: 0.93, verified: false, source_document_id: "d-lab-dec" },
    { id: "i4", kind: "observation", label: "Urine albumin", value: "trace", unit: null, date: "2026-12-04", confidence: 0.6, verified: false, source_document_id: "d-lab-dec" },
  ],
  "d-rx-oct": [
    { id: "i5", kind: "medication", label: "Metformin 1000 mg BD", value: null, unit: null, date: "2026-10-14", confidence: 0.97, verified: true, source_document_id: "d-rx-oct" },
    { id: "i6", kind: "medication", label: "Insulin glargine 12 U HS", value: null, unit: null, date: "2026-10-14", confidence: 0.93, verified: true, source_document_id: "d-rx-oct" },
    { id: "i7", kind: "allergy", label: "Sulfonamides", value: null, unit: null, date: null, confidence: 0.9, verified: true, source_document_id: "d-rx-oct" },
  ],
  "d-lab-jun": [
    { id: "i8", kind: "observation", label: "HbA1c", value: "7.1", unit: "%", date: "2026-06-12", confidence: 0.95, verified: true, source_document_id: "d-lab-jun" },
    { id: "i9", kind: "observation", label: "Creatinine", value: "1.1", unit: "mg/dL", date: "2026-06-12", confidence: 0.95, verified: true, source_document_id: "d-lab-jun" },
    { id: "i10", kind: "observation", label: "BP", value: "138/88", unit: "mmHg", date: "2026-06-12", confidence: 0.95, verified: true, source_document_id: "d-lab-jun" },
  ],
};

export const extractedText: Record<string, string> = {
  "d-lab-dec": "SRL Diagnostics, Chennai\nPatient: Lakshmi Narayanan  54 F\nCollected: 04/12/2026\n\nHbA1c                8.2 %        (4.0 - 5.6)\nSerum creatinine     1.3 mg/dL    (0.6 - 1.2)\nBlood pressure       150/94 mmHg\nUrine albumin        Trace\n\nReported by: Dr. K. Iyer, MD (Path)",
  "d-rx-oct": "Govt. General Hospital OPD\nRx\n1. Tab Metformin 1000 mg  1-0-1\n2. Inj Insulin glargine 12 U at bedtime\nAllergy: Sulfa drugs",
  "d-lab-jun": "HbA1c 7.1 %\nCreatinine 1.1 mg/dL\nBP 138/88",
};

const cite = (id: string, label: string) => ({ document_id: id, label });

export const summary = {
  id: "s1",
  patient_id: P,
  language: "en",
  generated_at: "2026-12-01T10:00:00Z",
  grounding: { score: 0.94, method: "nli", unsupported_count: 1 },
  alerts: [
    { level: "warning", kind: "abnormal_lab", text: "HbA1c rose from 7.1 % (Jun 2026) to 8.2 % (Dec 2026); above target despite insulin.", citations: [cite("d-lab-dec", "Lab report · 05 Dec 2026"), cite("d-lab-jun", "Lab report · 13 Jun 2026")] },
    { level: "critical", kind: "allergy", text: "Sulfonamide allergy recorded. Avoid sulfonylureas and co-trimoxazole.", citations: [cite("d-rx-oct", "Prescription · 14 Oct 2026")] },
  ],
  sections: [
    { key: "complaint", title: "Complaint", items: [{ text: "Follow-up for type 2 diabetes; reports tingling in both feet.", citations: [cite("d-rx-oct", "Prescription · 14 Oct 2026")], verified: true, grounded: true }] },
    { key: "medications", title: "Medications", items: [
      { text: "Metformin 1000 mg twice daily", citations: [cite("d-rx-oct", "Prescription · 14 Oct 2026")], verified: true, grounded: true },
      { text: "Insulin glargine 12 units at bedtime", citations: [cite("d-rx-oct", "Prescription · 14 Oct 2026")], verified: true, grounded: true, severity: "high" },
    ] },
    { key: "problems", title: "Problems", items: [
      { text: "Type 2 diabetes mellitus, poorly controlled", citations: [cite("d-lab-dec", "Lab report · 05 Dec 2026")], verified: false, grounded: true },
      { text: "Hypertension", citations: [cite("d-lab-dec", "Lab report · 05 Dec 2026")], verified: false, grounded: true },
      { text: "Possible early diabetic nephropathy", citations: [], verified: false, grounded: false },
    ] },
    { key: "labs", title: "Labs", items: [{ text: "HbA1c 7.1→8.2 (Jun 2026→Dec 2026)", citations: [cite("d-lab-dec", "Lab report")], verified: false, grounded: true }] },
    { key: "encounters", title: "Encounters", items: [{ text: "OPD visit 14 Oct 2026: insulin started.", citations: [cite("d-rx-oct", "Prescription · 14 Oct 2026")], verified: true, grounded: true }] },
    { key: "allergies", title: "Allergies", items: [{ text: "Sulfonamides", citations: [cite("d-rx-oct", "Prescription")], verified: true, grounded: true }] },
  ],
};

export const interactions = {
  checked_at: "2026-12-22T09:00:00Z",
  medications: [{ name: "metformin" }, { name: "insulin glargine" }],
  interactions: [],
  allergy_conflicts: [],
};

export const audit = {
  entries: [
    { id: "a1", at: "2026-12-22T09:12:00Z", actor_name: "Dr. Anitha Rao", actor_role: "doctor", action: "view_summary", resource_type: "patient", resource_id: P, break_glass: false },
    { id: "a2", at: "2026-12-22T08:55:00Z", actor_name: "Suresh Kumar", actor_role: "reception", action: "verify_items", resource_type: "document", resource_id: "d-rx-oct", break_glass: false },
    { id: "a3", at: "2026-12-21T22:40:00Z", actor_name: "Dr. M. Pillai", actor_role: "doctor", action: "break_glass", resource_type: "patient", resource_id: P, break_glass: true },
  ],
};
