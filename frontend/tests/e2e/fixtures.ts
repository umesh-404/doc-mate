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

/* ---- platform (facilities, departments, visits) ---- */

export const facility = { id: "f-1", name: "Government District Hospital, Madurai", code: "GDH-MDU", hfr_id: null, state: "Tamil Nadu", district: "Madurai", timezone: "Asia/Kolkata", is_active: true, created_at: "2026-01-01T00:00:00Z" };
export const departments = [
  { id: "dep-gen", facility_id: "f-1", name: "General Medicine OPD", code: "GEN", token_prefix: "GM", is_active: true },
  { id: "dep-dia", facility_id: "f-1", name: "Diabetology OPD", code: "DIA", token_prefix: "DB", is_active: true },
];
export const assignments = [
  { id: "as-rec", user_id: "u-rec", facility_id: "f-1", department_id: "dep-gen", role_context: "reception", is_active: true, created_at: "2026-01-01T00:00:00Z" },
  { id: "as-doc", user_id: "u-doc", facility_id: "f-1", department_id: null, role_context: "doctor", is_active: true, created_at: "2026-01-01T00:00:00Z" },
];

const visitBase = {
  facility_id: "f-1",
  department_id: "dep-gen",
  visit_date: "2026-12-22",
  source: "walk_in",
  external_ref: null,
  assigned_doctor_id: null,
  encounter_id: null,
  manual_priority: null,
  priority_reason: null,
  cancel_reason: null,
  called_at: null,
  consult_started_at: null,
  completed_at: null,
  no_show_at: null,
  cancelled_at: null,
};

export const visits = [
  { ...visitBase, id: "v-1", patient_id: patients[0]!.id, token_number: 12, token_label: "GM-012", status: "in_consult", complaint: "Diabetes follow-up, tingling feet", checked_in_at: "2026-12-22T03:40:00Z", consult_started_at: "2026-12-22T04:20:00Z", assigned_doctor_id: "u-doc" },
  { ...visitBase, id: "v-2", patient_id: patients[1]!.id, token_number: 13, token_label: "GM-013", status: "waiting", complaint: "Chest discomfort on walking", checked_in_at: "2026-12-22T03:52:00Z" },
  { ...visitBase, id: "v-3", patient_id: patients[2]!.id, token_number: 14, token_label: "GM-014", status: "called", complaint: null, checked_in_at: "2026-12-22T04:05:00Z", called_at: "2026-12-22T04:30:00Z" },
  { ...visitBase, id: "v-4", patient_id: patients[3]!.id, token_number: 11, token_label: "GM-011", status: "done", complaint: "Fever three days", checked_in_at: "2026-12-22T03:31:00Z", completed_at: "2026-12-22T04:10:00Z" },
];

/** `GET /visits/worklist` rows: the visit plus the patient's display fields. */
export const worklist = visits.map((v) => {
  const p = patients.find((x) => x.id === v.patient_id)!;
  return { ...v, patient_name: p.full_name, uhid: `GDH-2026-0000${v.token_number}`, age: p.age, sex: p.sex };
});

export const queuePage = {
  department_id: "dep-gen",
  date: "2026-12-22",
  order: "token",
  total: visits.length,
  limit: 200,
  offset: 0,
  disclaimer: null,
  items: [...visits]
    .sort((a, b) => a.token_number - b.token_number)
    .map((v) => {
      const p = patients.find((x) => x.id === v.patient_id)!;
      return {
        visit_id: v.id,
        patient_id: v.patient_id,
        patient_name: p.full_name,
        uhid: null,
        age: p.age,
        sex: p.sex,
        token_number: v.token_number,
        token_label: v.token_label,
        status: v.status,
        source: v.source,
        complaint: v.complaint,
        assigned_doctor_id: v.assigned_doctor_id,
        encounter_id: null,
        manual_priority: null,
        priority_reason: null,
        checked_in_at: v.checked_in_at,
        called_at: v.called_at,
        consult_started_at: v.consult_started_at,
        completed_at: v.completed_at,
        suggested_rank: null,
        suggested_level: null,
        suggestion_reason: null,
      };
    }),
};

/** Structured observations as GET /patients/{id}/observations returns them. */
export const observations = (items["d-lab-dec"] as { id: string; label: string; value: string; unit: string | null; date: string; confidence: number; verified: boolean; source_document_id: string }[])
  .concat(items["d-lab-jun"] as never[])
  .map((i) => ({
    id: i.id,
    label: i.label,
    value: i.value,
    value_num: Number.isFinite(Number(i.value)) ? Number(i.value) : null,
    unit: i.unit,
    effective_date: i.date,
    reference_range: i.label === "HbA1c" ? { low: 4, high: 5.6, text: "4.0 - 5.6", source: "report" } : i.label === "Creatinine" ? { low: 0.6, high: 1.2, text: "0.6 - 1.2", source: "report" } : null,
    flag: i.label === "HbA1c" && i.value === "8.2" ? "H" : i.label === "Creatinine" && i.value === "1.3" ? "H" : null,
    verified: i.verified,
    review_status: i.verified ? "verified" : "pending",
    confidence: i.confidence,
    source_document_id: i.source_document_id,
    citation: i.source_document_id === "d-lab-dec" ? { page: 1, bbox: [0.08, 0.3, 0.62, 0.36], quote: `${i.label} ${i.value}` } : null,
  }));

export const adminUsers = [
  { id: "u-adm", email: "it@hospital.test", full_name: "IT Admin", role: "admin", is_active: true, must_change_password: false, mfa_enabled: true, failed_login_count: 0, locked_until: null, last_login_at: "2026-12-22T03:00:00Z", password_changed_at: "2026-11-01T00:00:00Z", created_at: "2026-01-01T00:00:00Z" },
  { id: "u-doc", email: "a.rao@hospital.test", full_name: "Dr. Anitha Rao", role: "doctor", is_active: true, must_change_password: false, mfa_enabled: true, failed_login_count: 0, locked_until: null, last_login_at: "2026-12-22T03:30:00Z", password_changed_at: "2026-11-01T00:00:00Z", created_at: "2026-01-01T00:00:00Z" },
  { id: "u-rec", email: "s.kumar@hospital.test", full_name: "Suresh Kumar", role: "reception", is_active: true, must_change_password: false, mfa_enabled: false, failed_login_count: 5, locked_until: "2099-01-01T00:00:00Z", last_login_at: "2026-12-21T09:00:00Z", password_changed_at: "2026-11-01T00:00:00Z", created_at: "2026-01-01T00:00:00Z" },
  { id: "u-old", email: "m.pillai@hospital.test", full_name: "Dr. M. Pillai", role: "doctor", is_active: false, must_change_password: true, mfa_enabled: false, failed_login_count: 0, locked_until: null, last_login_at: null, password_changed_at: null, created_at: "2026-01-01T00:00:00Z" },
];

export const feedbackStats = {
  since: "2026-11-22T00:00:00Z",
  facility_id: null,
  total: 32,
  by_kind: { wrong: 4, missing: 7, unclear: 2, helpful: 19 },
  by_section: [
    { section_key: "medications", total: 9, by_kind: { wrong: 2, missing: 4, unclear: 0, helpful: 3 } },
    { section_key: "labs", total: 8, by_kind: { wrong: 2, missing: 1, unclear: 1, helpful: 4 } },
    { section_key: "problems", total: 6, by_kind: { wrong: 0, missing: 1, unclear: 1, helpful: 4 } },
    { section_key: "encounters", total: 5, by_kind: { wrong: 0, missing: 1, unclear: 0, helpful: 4 } },
    { section_key: "complaint", total: 4, by_kind: { wrong: 0, missing: 0, unclear: 0, helpful: 4 } },
  ],
  latest: [
    { id: "fb1", created_at: "2026-12-21T10:12:00Z", summary_id: "s1", facility_id: "f-1", kind: "missing", section_key: "medications", item_index: null, has_note: true },
    { id: "fb2", created_at: "2026-12-20T09:40:00Z", summary_id: "s1", facility_id: "f-1", kind: "wrong", section_key: "labs", item_index: 0, has_note: false },
  ],
};

export const displayBoard = { department: { name: "General Medicine OPD" }, now_serving: ["GM-012"], next: ["GM-013", "GM-014", "GM-015", "GM-016"], updated_at: "2026-12-22T04:31:00Z" };

/* ---- data-principal requests and incidents (docs/api/compliance.md) ---- */

const NOW = Date.now();
const at = (hours: number) => new Date(NOW + hours * 3600_000).toISOString();

function request(over: Record<string, unknown>) {
  return {
    id: "dr-0",
    patient_id: P,
    patient_ref: P,
    facility_id: "f-1",
    patient_name: "Lakshmi Narayanan",
    patient_uhid: "GDH-MDU-000123",
    kind: "access",
    status: "received",
    requester_relationship: "self",
    requester_name: null,
    requester_contact: null,
    verification_method: "photo_id_in_person",
    details: null,
    payload: null,
    received_at: at(-48),
    due_at: at(24 * 28),
    due_basis: "hospital_policy",
    overdue: false,
    closed_at: null,
    resolution: null,
    linked_item_ids: null,
    patient_restricted: false,
    retention_until: null,
    created_at: at(-48),
    ...over,
  };
}

export const dataRequests = [
  request({ id: "dr-griev", kind: "grievance", received_at: at(-24 * 95), due_at: at(-24 * 5), due_basis: "dpdp_rule_14_3", overdue: true, patient_name: "Ramesh Gupta", patient_uhid: "GDH-MDU-000201", patient_id: patients[1]!.id, patient_ref: patients[1]!.id, details: "My report was shown to another patient's relative at the counter." }),
  request({ id: "dr-erase", kind: "erasure", status: "in_review", received_at: at(-24 * 6), due_at: at(24 * 24), details: "Moving to another state; please stop using my records." }),
  request({ id: "dr-access" }),
  request({ id: "dr-done", kind: "access", status: "fulfilled", received_at: at(-24 * 20), due_at: at(24 * 10), closed_at: at(-24 * 18), patient_name: "Fatima Sheikh", patient_uhid: "GDH-MDU-000377", patient_id: patients[3]!.id, patient_ref: patients[3]!.id }),
];

export const requestEvents: Record<string, unknown[]> = {
  "dr-erase": [
    { at: at(-24 * 6), actor_role: "reception", event: "created", to_status: "received", note: null },
    { at: at(-24 * 5), actor_role: "admin", event: "in_review", from_status: "received", to_status: "in_review", note: "Identity confirmed at the desk." },
  ],
};

function incident(over: Record<string, unknown>) {
  return {
    id: "inc-0",
    facility_id: "f-1",
    title: "Lost laptop with exported OPD reports",
    description: null,
    category: "data_leak",
    severity: "high",
    status: "open",
    detected_at: at(-2),
    occurred_at: null,
    personal_data_breach: true,
    affected_principals_estimate: 40,
    data_categories: null,
    cert_in_due_at: at(4),
    cert_in_reported_at: null,
    cert_in_reference: null,
    board_intimated_at: null,
    board_report_due_at: at(70),
    board_report_at: null,
    board_reference: null,
    principals_notified_at: null,
    principals_notified_count: null,
    principals_channel: null,
    contained_at: null,
    closed_at: null,
    obligations: [
      { obligation: "cert_in_report", authority: "CERT-In", due_at: at(4), due_rule: "within 6 hours of noticing (CERT-In Directions 2022)", done_at: null, done: false, overdue: false, late: false },
      { obligation: "board_intimation", authority: "Data Protection Board", due_at: null, due_rule: "without delay (DPDP Rules 2025, rule 7)", done_at: null, done: false, overdue: false, late: false },
      { obligation: "board_detailed_report", authority: "Data Protection Board", due_at: at(70), due_rule: "within 72 hours of becoming aware (DPDP Rules 2025, rule 7)", done_at: null, done: false, overdue: false, late: false },
      { obligation: "principal_notification", authority: "Data principals", due_at: null, due_rule: "without delay (DPDP Rules 2025, rule 7)", done_at: null, done: false, overdue: false, late: false },
    ],
    ...over,
  };
}

export const incidents = [
  incident({ id: "inc-laptop" }),
  incident({
    id: "inc-phish",
    title: "Phishing e-mail to OPD staff",
    category: "identity_theft_phishing",
    severity: "medium",
    status: "closed",
    detected_at: at(-24 * 9),
    personal_data_breach: false,
    cert_in_due_at: at(-24 * 9 + 6),
    cert_in_reported_at: at(-24 * 9 + 3),
    closed_at: at(-24 * 7),
    board_report_due_at: null,
    obligations: [
      { obligation: "cert_in_report", authority: "CERT-In", due_at: at(-24 * 9 + 6), due_rule: "within 6 hours of noticing (CERT-In Directions 2022)", done_at: at(-24 * 9 + 3), done: true, overdue: false, late: false },
    ],
  }),
];

export const incidentMeta = {
  categories: ["unauthorised_access", "data_breach", "data_leak", "malicious_code", "identity_theft_phishing", "other"],
  cert_in_hours: 6,
  board_report_hours: 72,
};

export const notificationsDue = (incidents[0]!.obligations as { obligation: string; due_at: string | null }[]).map((o) => ({
  ...o,
  incident_id: "inc-laptop",
  title: incidents[0]!.title,
  severity: "high",
  seconds_left: o.due_at ? Math.round((Date.parse(o.due_at) - NOW) / 1000) : null,
}));
