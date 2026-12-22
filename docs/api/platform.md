# Platform API: hospitals, OPD visits, queue, jobs and review

This covers the hospital model (facilities, departments, staff assignments),
patient identity (UHID and the duplicate check), OPD visits and the department
token queue, document-processing jobs, and clinical-item review. Auth and admin
endpoints are documented in `auth-admin.md`; data-principal requests, the
consent notice, retention and incidents in `compliance.md`. Document files, observations,
patient search, summary feedback and the public waiting-room display are in
`clinical.md`.

## Conventions

- **Auth.** Every endpoint needs an authenticated user (the cookie or a bearer token).
- **Roles.** Roles are named as `reception`, `doctor` and `admin`. "Staff" means any of the three.
- **Errors.** Errors on these endpoints use `{"detail": {"code": "<snake_case>", "message": "<text>"}}`.
- **Facility scoping.** A user sees only the patients, visits, departments and documents of facilities where they hold an active staff assignment. Anything outside that scope returns **404**, not 403, so the response does not reveal that the record exists. A patient with no facility is visible to nobody.
- **Scoped existing routes.** The same scope check (`app.core.scoping.require_patient_access`) now guards these existing patient-scoped routes:
  - `GET /patients`, `GET /patients/{id}`
  - `/summary`, `/summary/translated`, `/summary/plain`
  - `/triage`, `/interactions`
  - `/consent`, `/audit`, `/consult` (GET and POST), `GET /consult/{note_id}`, `POST /consult/{note_id}/verify`
  - `/fhir`, `/codes`, `/summary/evaluation`, `POST /search`
  - `GET /documents?patient_id=`, `GET /documents/{id}`, `GET /documents/{id}/file`
  - `/observations`, `POST /summaries/{id}/feedback` (see `clinical.md`)
  - `POST /patients/{id}/summary`, `POST /documents`, `POST /documents/{id}/verify`
- **Dates.** "Today" is the facility's local date. It uses `facilities.timezone`, which defaults to `Asia/Kolkata`.

## Facilities, departments, staff

| Method and path | Role | Purpose |
|---|---|---|
| `POST /facilities` | admin | Create a facility |
| `GET /facilities` | staff | Facilities I am assigned to (admins see all) |
| `GET /facilities/{facility_id}` | staff | One facility (404 if not mine) |
| `PATCH /facilities/{facility_id}` | admin | Update name, HFR id, state, district, timezone or `is_active` |
| `POST /facilities/{facility_id}/departments` | admin | Create a department |
| `GET /facilities/{facility_id}/departments?include_inactive=false` | staff | List departments |
| `PATCH /departments/{department_id}` | admin | Update name, `token_prefix` or `is_active` |
| `POST /staff-assignments` | admin | Assign a user (idempotent; reactivates an existing row) |
| `GET /staff-assignments?user_id=&facility_id=&include_inactive=` | staff | Admins see anyone's assignments, others only their own |
| `DELETE /staff-assignments/{assignment_id}` | admin | Deactivate an assignment (204). Access is removed immediately |

**Facility body**

```json
{ "name": "Govt General Hospital", "code": "GGH", "hfr_id": "IN2710000001",
  "state": "Karnataka", "district": "Mysuru", "timezone": "Asia/Kolkata" }
```

- `code` is upper-cased and must be unique, and so must `hfr_id` (409 `facility_exists` otherwise).
- An unknown timezone returns 422 `invalid_timezone`.

**Department body**

```json
{ "name": "General Medicine", "code": "MED", "token_prefix": "MED" }
```

- `code` is unique within a facility (409 `department_exists`).
- `token_prefix` defaults to `code`.

**Assignment body**

```json
{ "user_id": "...", "facility_id": "...", "department_id": null, "role_context": "doctor" }
```

- `role_context` is one of `reception`, `doctor`, `nurse`, `records` or `admin`.
- A doctor's worklist uses their `doctor` assignments that name a department.

## Patients: facility and UHID

`POST /patients` (reception) now takes two optional fields: `facility_id` and `uhid`.

- **Facility.**
  - Without `facility_id`, the caller must be assigned to exactly one facility. Otherwise the API returns 422 `facility_required`, or 403 `no_facility_assignment` when the caller has no assignment at all.
  - With `facility_id`, the facility must be one of the caller's (403 `facility_not_assigned`).
- **UHID.**
  - Without `uhid`, one is generated race-safely as `<FACILITY CODE>-<YEAR>-<6-digit sequence>`, for example `GGH-2026-000123`.
  - A supplied `uhid` must be unique within the facility (409 `uhid_exists`).
- **ABHA.** An ABHA number that is already registered returns 409 `abha_exists`.

`PatientRead` now also includes `facility_id` and `uhid`.

### `POST /patients/duplicate-check` (reception, admin)

Run this before registering a patient. The body takes any of `full_name`, `date_of_birth`, `age`, `phone`, `abha_id`, `uhid` and `facility_id`. The optional query parameter `limit` (1-50) defaults to 10.

```json
{
  "candidates": [
    { "patient_id": "...", "facility_id": "...", "uhid": "GGH-2026-000041",
      "full_name": "Ramesh Kumar", "date_of_birth": "1970-05-01", "age": null,
      "phone_last4": "2345", "match": "likely", "score": 99,
      "reasons": ["Very similar name", "Same phone number"] }
  ],
  "abha_registered_elsewhere": false
}
```

The `match` values are:

| `match` | When it applies |
|---|---|
| `exact_abha` | The ABHA number matches |
| `exact_uhid` | The UHID matches |
| `likely` | The name is similar (score at least 75) and either the phone (last 10 digits) or the DOB matches |
| `possible` | The name is very similar (score at least 90) and the age is compatible, or the phone and DOB both match |

- Names are compared with RapidFuzz `WRatio`, which handles reordered words and spelling variants.
- Only in-scope patients are returned.
- If the ABHA number belongs to a patient at a facility the caller cannot see, the response sets only `abha_registered_elsewhere: true` and gives no details of that patient.

## OPD visits and tokens

A visit is one patient registration for a department on one day.

**Statuses**

| From | Allowed next statuses |
|---|---|
| `waiting` | `called`, `in_consult`, `no_show`, `cancelled` |
| `called` | `waiting`, `in_consult`, `no_show`, `cancelled` |
| `in_consult` | `done` |
| `no_show` | `waiting` (the patient arrived late) |
| `done` | none (terminal) |
| `cancelled` | none (terminal) |

- Each state change stamps its own timestamp: `checked_in_at`, `called_at`, `consult_started_at`, `completed_at`, `no_show_at` or `cancelled_at`.
- Moving to `in_consult` or `done` needs a doctor or admin (403 `doctor_required`).
- **Starting a consult opens an Encounter**, with the facility, department, practitioner and complaint as its reason. `done` closes it (`status=finished`, `ended_at`). The visit carries `encounter_id`.

**Tokens**

- Token numbers are unique per department per day. They are allocated with an atomic upsert on `token_counters`, so concurrent registrations never get the same number, and a rolled-back registration does not use one up.
- The token label is `<token_prefix>-<NNN>`, for example `MED-007`.
- A patient can hold only one active (`waiting`, `called` or `in_consult`) visit per department per day (409 `visit_already_active`). A database partial unique index enforces this as well.

| Method and path | Role | Purpose |
|---|---|---|
| `POST /visits` | reception, admin | Register a visit and allocate its token |
| `GET /visits/{visit_id}` | staff | One visit |
| `POST /visits/{visit_id}/status` | staff (doctor for `in_consult` and `done`) | Change status. Body: `{status, reason?}` (`reason` is stored for cancellations). An illegal move returns 409 `invalid_transition` |
| `POST /visits/{visit_id}/priority` | staff | Staff override of the suggested order. Body: `{manual_priority: 0-999 or null, reason?}`. Lower values come sooner; `null` clears the override. Waiting or called visits only |
| `POST /visits/{visit_id}/assign` | staff | Assign a doctor. Body: `{doctor_id or null}`. The doctor must hold an active assignment at the visit's facility (422 `invalid_doctor`); the same rule applies to `assigned_doctor_id` on `POST /visits` |
| `GET /visits/worklist?date=&include_unassigned=true&include_finished=false` | doctor, admin | My queue: visits assigned to me, plus unassigned visits in departments where I am assigned as a doctor. Default is today, in token order. Each row is a visit plus the patient's `patient_name`, `uhid`, `age` and `sex`. Audited as `list_patients` with `resource_type=worklist` |
| `POST /departments/{department_id}/visits/import?dry_run=false` | reception, admin | CSV token import (multipart field `file`) |

**`POST /visits` body**

```json
{ "patient_id": "...", "department_id": "...", "complaint": "fever 3 days",
  "assigned_doctor_id": null, "source": "walk_in", "external_ref": null }
```

- `source` is one of `walk_in`, `scan_share`, `import` or `appointment`.
- `external_ref` holds an outside token id, such as an ABDM Scan and Share token.
- The patient must belong to the department's facility (422 `patient_not_in_facility`).

**CSV import**

- The CSV must be UTF-8, under 1 MB and at most 2,000 rows.
- The header must include `patient_id`, `uhid` or `abha_id`. Optional columns are `complaint`, `source` (default `import`) and `external_ref`.
- Only patients who are already registered are matched.
- The response is `{dry_run, created, tokens: ["MED-001", ...], errors: [{row, code, message}]}`. Row numbers count the header as row 1.
- Rows that fail are skipped. The error codes are `patient_not_found`, `visit_already_active`, `invalid_source` and `too_many_rows`.
- `dry_run=true` predicts the tokens without writing anything or using up a token number.

Registering a visit, changing its status, or setting a priority also queues **summary pre-generation** for the department. The worker prepares summaries for the next `SUMMARY_PREGEN_AHEAD` (default 3) waiting patients whose summary is missing or stale, so the summary is ready before the patient walks in.

## Department queue

### `GET /departments/{department_id}/queue` (staff)

**Query parameters**

| Parameter | Default | Meaning |
|---|---|---|
| `date` | today | The day to list |
| `status` | all | Repeatable, for example `status=waiting&status=called` |
| `order` | `token` | `token` or `suggested` |
| `limit` | 50 | Page size, at most 200 |
| `offset` | 0 | Page offset |

**Ordering**

- `order=token` is the real queue. It sorts by token number, then id, so pages are stable.
- `order=suggested` is a view only and never changes tokens or statuses. It lists:
  1. visits `in_consult`;
  2. waiting or called visits with a staff `manual_priority`, lowest first;
  3. the rest, in the triage suggestion order (level, then score, then token);
  4. finished visits.
- Waiting and called visits get `suggested_rank`, `suggested_level` (`emergency`, `urgent` or `routine`) and `suggestion_reason`.
- **The numeric triage score is never returned by this endpoint.** `disclaimer` is set whenever the suggested order is returned.

The response looks like this:

```json
{ "department_id": "...", "date": "2026-12-22", "order": "token", "total": 42,
  "limit": 50, "offset": 0, "disclaimer": null,
  "items": [ { "visit_id": "...", "patient_id": "...", "patient_name": "...", "uhid": "...",
               "age": 58, "sex": "F", "token_number": 7, "token_label": "MED-007",
               "status": "waiting", "source": "walk_in", "complaint": "...",
               "assigned_doctor_id": null, "encounter_id": null,
               "manual_priority": null, "priority_reason": null,
               "checked_in_at": "...", "called_at": null, "consult_started_at": null,
               "completed_at": null, "suggested_rank": null, "suggested_level": null,
               "suggestion_reason": null } ] }
```

### `GET /departments/{department_id}/queue/display` (staff)

This is for a counter display used by signed-in staff. It returns token labels only, with no names and no triage information. An unattended waiting-room screen uses a display token and the public `GET /display/{token}` instead (see `clinical.md`):

```json
{ "department_id": "...", "department_name": "General Medicine", "date": "2026-12-22",
  "now_serving": ["MED-006"], "up_next": ["MED-007", "MED-008"], "waiting_count": 14 }
```

### `GET /triage/queue?department_id=&limit=` (changed)

- This route now scores **today's active visits only**: one department when `department_id` is given, otherwise every department of the caller's facilities. It no longer scores every patient ever registered.
- `waiting_since` is the visit's real `checked_in_at`.
- Entries now carry `visit_id` and `token_label`.

## Document processing (job queue)

Background work runs on Procrastinate, a Postgres job queue, in a separate worker process: `python -m app.worker`.

**Queues**

| Queue | Work |
|---|---|
| `ocr` | Classification and extraction |
| `embed` | Chunks and embeddings |
| `llm` | Summaries and pre-generation |
| `maintenance` | The reaper (every 5 minutes) and a nightly prune of succeeded job rows older than 7 days |

**Behaviour**

- **Transactional enqueue.** Jobs are deferred in the same transaction as the document row.
- **Idempotent.** Extracted items are upserted by a natural key per document. Human-reviewed items are never deleted or duplicated, and chunks are rebuilt.
- **One job per document at a time.** A per-document lock enforces this.
- **Duplicates collapse.** A waiting job for the same document or patient absorbs repeat requests. Ten clicks on "generate summary" queue one job.
- **Retries.** Failures are retried `JOB_MAX_RETRIES` times (default 3) with exponential backoff of `JOB_BACKOFF_BASE^n` seconds (default 4, 16, 64).
- **Dead letter.** After the last attempt, or after a permanent error such as a missing file, the document becomes `failed`. Its `error` holds the exception type only, never document text.
- **Reaper.** The reaper retries jobs whose worker stopped sending heartbeats. It also re-queues documents left in `processing` or `uploaded` for `STUCK_JOB_MINUTES` (default 15) with no live job, and dead-letters those that have used every attempt.

| Method and path | Role | Purpose |
|---|---|---|
| `GET /documents/{document_id}/processing` | staff | `{document_id, patient_id, status, attempts, last_job_id, error, processing_started_at, processed_at, updated_at}` |
| `GET /jobs/documents?status=failed&limit=&offset=` | reception, admin | Documents by state in my facilities. The default `failed` is the dead-letter list. Response: `{total, items: [...]}` |
| `POST /documents/{document_id}/reprocess?force=false` | reception, admin | Re-queue extraction (202). A document in `processing` needs `force` (409 `already_processing`). A `verified` document needs `force` (409 `already_verified`) because it goes back to review. Reviewed items are kept |

`DocumentDetail` (`GET /documents/{id}`) now also includes `processing_attempts` and `processed_at`.

## Clinical-item review and provenance

Each extracted item now carries these fields:

| Field | Meaning |
|---|---|
| `review_status` | `pending`, `verified`, `edited` or `rejected` |
| `verified_by_user_id` | Who reviewed the item |
| `verified_at` | When it was reviewed |
| `review_reason` | The reason given for an edit or rejection |
| `original_values` | The machine-extracted values before the first edit |

`verified` is still returned, and is true exactly when `review_status` is `verified` or `edited`.

| Method and path | Role | Purpose |
|---|---|---|
| `POST /documents/{id}/verify` (changed) | reception | Accepts items as before, and now records `verified_by` and `verified_at`. Rejected items stay rejected. Refused with 409 `document_not_ready` unless the document is `extracted` or `verified` |
| `PATCH /clinical-items/{item_id}` | reception, doctor | Correct an item. Body: `{label?, value?, unit?, effective_date?, reason}`. Keeps `original_values` and counts as verified by the editor. A re-ingestion matches the edited row and does not re-add the original |
| `POST /clinical-items/{item_id}/reject` | reception, doctor | Body: `{reason}`. A rejected item is excluded from summaries, alerts, triage and evaluation |
| `POST /clinical-items/{item_id}/reset` | reception, doctor | Back to `pending` |

Admin is not a clinical role and gets 403 on these routes. Each edit, reject
and reset writes an audit row (`verify_items`, `resource_type=clinical_item`,
`details.kind` = `item_edit`, `item_reject` or `item_reset`) in the same
transaction as the change.

## Summary correctness (changed behaviour)

- **GET routes never write.**
  - `GET /patients/{id}/summary/translated` and `/summary/plain` transform the latest *persisted* summary: the English one if it exists, otherwise the newest. They return 404 `summary_not_found` when there is none.
  - The translated view returns the source summary's `id` and `generated_at`. The plain view adds `summary_id` and `generated_at`.
  - Derived views are cached in memory per summary, language and view. Nothing is stored in the database.
- **Verification gate in code.**
  - Only verified (or edited) items reach generation, safety alerts and the citable set.
  - Unverified extractions appear only as `flags` lines saying that N items from a given source await verification. The values are not shown, and these lines have `verified: false`.
  - An unverified allergy also adds a `missing_data` warning alert.
  - Narrative chunks come only from documents whose status is `verified`.
  - Every non-flag line is marked `verified: true`.
- **Staleness.** `SummaryRead` gains these fields:
  - `covered_document_ids`: the documents the summary drew on.
  - `unverified_item_count`: how many extracted items were left out.
  - `is_stale`: true when any document or item of the patient changed after generation (an upload, status change, verification, edit or rejection). It is computed on `GET /patients/{id}/summary`, and is `null` in the translated view.
- **Citations.** Each citation is `{document_id, label, page, bbox, quote}`; the last three are optional and come from the cited item's extraction data (see `docs/LLM.md`, Summary safety).
- **Empty record wording.** When no verified item exists, the `missing_data` alerts say why: no documents uploaded; N documents not processed yet; N documents could not be read; or N extracted items awaiting verification (with the count). The UI marks a summary stale whenever `is_stale` is true, not only when a document is added, and offers "Prepare again".
- **Generation is a durable job.** `POST /patients/{id}/summary` still returns `202 {"status": "generating"}`.

## Worker and settings

**Commands**

- Start the worker with `python -m app.worker`.
- Migrate with `alembic upgrade head`. Migration `0005` merges the Procrastinate schema branch (`procrastinate.contrib.alembic:versions`, listed in `alembic.ini`).
- In development, `python -m scripts.seed_facility` creates a demo facility and department, assigns every user to it, and attaches patients that have no facility.

**Environment variables** (fields of `app.core.config.Settings`, also listed in `backend/.env.example`)

| Variable | Default | Meaning |
|---|---|---|
| `WORKER_CONCURRENCY` | 2 | Jobs one worker runs at once (sync tasks run in threads) |
| `WORKER_QUEUES` | `ocr,llm,embed,maintenance` | Queues this worker consumes; lets you split OCR and LLM workers |
| `JOB_QUEUE_MODE` | `eager` on SQLite, otherwise `procrastinate` | `eager` runs jobs in-process after commit, for tests |
| `JOB_MAX_RETRIES` | 3 | Retries after the first attempt |
| `JOB_BACKOFF_BASE` | 4 | Retry `n` waits `base^n` seconds |
| `STUCK_JOB_MINUTES` | 15 | Reaper threshold |
| `SUMMARY_PREGEN_AHEAD` | 3 | Next N waiting patients to pre-generate (0 turns it off) |
