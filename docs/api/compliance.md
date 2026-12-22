# Compliance API: data-principal requests, notice, retention, incidents

The legal background and the obligations each endpoint supports are in
[`../COMPLIANCE.md`](../COMPLIANCE.md). Conventions (auth, error shape,
404 for out-of-scope records) are as in [`platform.md`](platform.md). Role
and action names are in the matrix in [`auth-admin.md`](auth-admin.md).

Every route checks the role (`require_action`) first, then the facility
scope, then writes an audit row.

## Data-principal requests

| Method and path | Action | Roles | Audit |
|---|---|---|---|
| `POST /patients/{patient_id}/data-requests` | `data_request.create` | reception, admin | `data_request_create` |
| `GET /patients/{patient_id}/data-requests` | `data_request.list` | reception, admin | `view_data_request` |
| `GET /data-requests?status=&kind=&overdue=&limit=&offset=` | `data_request.list` | reception, admin | `view_data_request` |
| `GET /data-requests/{id}` | `data_request.read` | reception, admin | `view_data_request` |
| `POST /data-requests/{id}/transition` | `data_request.process` | admin | `data_request_update` |
| `POST /data-requests/{id}/notes` | `data_request.process` | admin | `data_request_update` |
| `GET /data-requests/{id}/export` | `data_request.export` | reception, admin | `data_export` |
| `GET /data-requests/{id}/export.html` | `data_request.export` | reception, admin | `data_export` |

The patient-addressed routes still reach a **restricted** (erased) record so
that the patient can complain or ask again; nothing else does.

**Create** body:

```json
{
  "kind": "access | correction | erasure | grievance | nomination",
  "verification_method": "photo_id_in_person | abha_otp | registered_phone_otp | guardian_with_id | nominee_with_proof | other",
  "requester_relationship": "self | parent | guardian | nominee | other",
  "requester_name": "required unless self",
  "requester_contact": "optional",
  "details": "what was asked, in the patient's words",
  "received_at": "optional, defaults to now; never in the future",
  "nominee": {"name": "", "relationship": "", "contact": ""},
  "corrections": [{"item_id": "uuid", "field": "value", "requested_value": "7.1"}]
}
```

`nominee` is required for a nomination. Response: the request with
`due_at`, `due_basis` (`dpdp_rule_14_3` for grievances, `hospital_policy`
otherwise) and `overdue`.

**Transition** body: `{"to_status": "in_review | fulfilled | rejected",
"note": "...", "corrected_item_ids": [...], "legal_hold": false}`.

- `received → in_review | rejected`; `in_review → fulfilled | rejected`;
  closed requests are final (`409 invalid_transition`).
- Rejection needs a `note` (the reason the patient is told); so does
  fulfilling a grievance (the resolution).
- Fulfilling a **correction** needs `corrected_item_ids`: items of this
  patient that were edited through `PATCH /clinical-items/{id}` since the
  request was received (`409 item_not_corrected` otherwise).
- Fulfilling an **erasure** restricts the record and returns
  `result.erasure` with the derived-data counts and `retention_until`.
- Fulfilling a **nomination** records the nominee.

Response: `{"request": {...}, "result": {...}}`.

**Export** (fulfilled access requests only; `409` otherwise, `410` once the
record is purged): JSON with `summary`, `documents`, `clinical_items`,
`consents`, `nominee`, `processing` (purposes, processors, retention) and
`access_history`. The `.html` variant is a printable page, sent with
`Cache-Control: no-store` and a restrictive CSP.

## Consent notice

| Method and path | Action | Roles |
|---|---|---|
| `GET /consent/notice?lang=en|hi|ta|te&facility_id=` | `consent.notice` | staff |
| `GET /consent/notice.html?lang=...` | `consent.notice` | staff |

Returns `version`, `language`, `review_status` (`approved_reference` for
English, `needs_professional_review` for the drafts), and `content`:
`data_items`, `purposes` (code, title, text), `processors`, `withdraw`,
`rights`, `grievance`, `board`. The consent endpoints accept
`notice_version`, `notice_language`, `purposes` (codes) and
`consenting_party`; `DELETE /patients/{id}/consent` accepts `channel`
and is open to reception.

## Retention

| Method and path | Action | Roles | Audit |
|---|---|---|---|
| `GET /admin/retention` | `retention.read` | admin | `view_retention` |
| `POST /admin/retention/run` `{"dry_run": true}` | `retention.run` | admin | `view_retention` for the run, plus `retention_purge` / `audit_purge` per item |

The overview lists the policy per class, a dry-run preview, the latest audit
checkpoints, and the counts of restricted records and legal holds. A run
returns the report (`patients_due`, `patients_purged`, `patients_failed`, `audit_rows_due`,
`files_deleted`, `audit_rows_purged`, `checkpoints`).

## Incidents

| Method and path | Action | Roles | Audit |
|---|---|---|---|
| `GET /incidents/meta` | `incident.read` | admin | — |
| `GET /incidents/notifications-due` | `incident.read` | admin | `view_incident` |
| `GET /incidents` | `incident.read` | admin | `view_incident` |
| `POST /incidents` | `incident.manage` | admin | `incident_create` |
| `GET /incidents/{id}` | `incident.read` | admin | `view_incident` |
| `PATCH /incidents/{id}` | `incident.manage` | admin | `incident_update` |

`detected_at` (default now, never in the future) starts the clocks:
`cert_in_due_at` = +6 h; for `personal_data_breach` also the Board
intimation (without delay), `board_report_due_at` = +72 h and principal
notification. Each incident carries `obligations[]` with `due_at`, `done`,
`overdue` and `late`. Record a report by setting `cert_in_reported_at`,
`board_intimated_at`, `board_report_at` or `principals_notified_at`.
`notifications-due` lists every open obligation of open incidents, soonest
first. Incidents with no facility are visible to every admin; others only
within the admin's facilities.
