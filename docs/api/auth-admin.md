# Authentication, authorization and administration

This document is the contract for sign-in, sessions, roles and account
administration in the Doc-mate API, together with the audit, rate-limit,
upload and production-guard behaviour that protects patient data.
`backend/tests/test_authz_matrix.py` checks that every action listed here is
documented and that every route enforces the matrix.

## Error shape

Every error raised by these layers has the form

```json
{"detail": {"code": "machine_readable_code", "message": "Human readable text"}}
```

Clients should branch on `code`. Some errors add extra keys, for example
`retry_after_seconds` on `rate_limited` and `account_locked`.

## Sessions and cookies

| Cookie       | Contents                    | Path    | Flags                                  |
|--------------|-----------------------------|---------|----------------------------------------|
| `dm_access`  | access JWT (15 min)         | `/`     | HttpOnly, SameSite=Lax, Secure in prod |
| `dm_refresh` | refresh JWT (7 days)        | `/auth` | HttpOnly, SameSite=Lax, Secure in prod |
| `dm_csrf`    | CSRF token (`nonce.hmac`)   | `/`     | readable by JS, SameSite=Lax, Secure   |

- **Access tokens** are HS256 JWTs. Their header carries a `kid` and their
  claims carry `sub`, `role`, `typ=access`, `jti`, `iat`, `exp` and `sid`.
  On every request the server checks that the session `sid` is still live,
  so logout, deactivation, password change and reuse detection take effect
  at once rather than at expiry.
- **Refresh tokens** are single use. Each `/auth/refresh` call rotates the
  token. The database stores only a SHA-256 of each refresh token, along
  with its `jti`, `kid`, its family (the session) and `replaced_by`.
- **Reuse detection.** If a refresh token that was already used is presented
  again, the server revokes the whole session (`reuse_detected`), writes a
  `refresh_reuse` audit row and returns 401 `refresh_reuse`. One exception:
  if the token was used less than 10 seconds ago and its successor has not
  been used yet, the server returns 409 `refresh_race` and revokes nothing.
  This covers two tabs refreshing at the same moment. The frontend should
  serialise refreshes and, on 409, retry the original request with the
  cookies it now has.
- **Idle expiry.** A session with no request for `SESSION_IDLE_MINUTES`
  (default 15) is revoked and answers 401 `session_expired`. Activity
  updates are written at most once a minute.
- **Key rotation.** Set a new `JWT_SECRET` and `JWT_KID`, and move the old
  key to `JWT_PREVIOUS_KEYS=oldkid:oldsecret`. Tokens signed with the old
  key keep verifying until they expire.
- **Bearer tokens.** `Authorization: Bearer <jwt>` still works for scripts
  and API clients. A form-encoded `POST /auth/login` (OAuth2 password form)
  also returns `access_token` in the response body. A JSON login returns
  cookies only.

### CSRF (double submit, session-bound)

Every unsafe method (POST/PUT/PATCH/DELETE) that is authenticated by cookie
must send `X-CSRF-Token` equal to the `dm_csrf` cookie. The token is
`nonce.HMAC(JWT_SECRET, sid.nonce)`, so a token planted from another session
does not validate. Requests carrying a Bearer header are exempt, because
browsers never attach that header on their own. `/auth/login` has no token
to check because no session exists yet. It also accepts an OAuth2 form post,
which another site can send, so it refuses a browser request from another
site (login CSRF): an `Origin` must be listed in `CORS_ORIGINS`, or the
browser must send `Sec-Fetch-Site: same-origin`. Requests with neither
header (scripts, API clients) are unaffected. A failed check returns 403
`csrf_failed`.

## Endpoints

| Method | Path                    | Body                                     | Result |
|--------|-------------------------|------------------------------------------|--------|
| POST   | `/auth/login`           | `{email, password, totp_code?}` (JSON) or OAuth2 form | `{user:{id,email,full_name,role,must_change_password,mfa_enabled,mfa_required}}` and sets cookies |
| POST   | `/auth/refresh`         | none (uses `dm_refresh`)                 | `{user}` and rotates cookies |
| POST   | `/auth/logout`          | none                                     | `{ok:true}`, revokes the session and clears cookies |
| GET    | `/auth/me`              | none                                     | `{user fields}` |
| POST   | `/auth/change-password` | `{current_password, new_password}`       | `{user fields}`, ends the user's other sessions |
| POST   | `/auth/mfa/setup`       | `{password}`                             | `{otpauth_uri, secret}` (pending until verified); 401 `invalid_credentials` if the password is wrong |
| POST   | `/auth/mfa/verify`      | `{code}`                                 | `{user fields}` with `mfa_enabled:true` |
| POST   | `/auth/mfa/disable`     | `{password, code}`                       | 403 `mfa_required_for_role` if the role requires MFA |

**Re-authentication.** `/auth/mfa/setup` and `/auth/mfa/disable` ask for the
current password even though the caller has a session, so a stolen session
cookie cannot bind an attacker's authenticator or remove the second factor.
Disable also needs a current code. A wrong password returns 401
`invalid_credentials`, issues nothing and writes an `mfa_enroll` audit row
with outcome 401. These 401s are about the body, not the session: the web
client shows them without refreshing or ending the session. The same is true
of `/auth/change-password` and of `mfa_invalid` from `/auth/mfa/verify`.

Login errors:

| Code                  | Status | Meaning |
|-----------------------|--------|---------|
| `invalid_credentials` | 401    | Wrong email or password. Both cases look identical, including timing. |
| `mfa_required`        | 401    | Password correct, MFA enabled, `totp_code` missing. |
| `mfa_invalid`         | 401    | Wrong or replayed code. Counts as a failed attempt. |
| `account_locked`      | 429    | Locked after repeated failures; sent with `Retry-After`. |
| `rate_limited`        | 429    | Too many attempts; sent with `Retry-After`. |

**Setup mode.** A user with `must_change_password` (new accounts and admin
resets), or a user whose role requires MFA but who has not enrolled, can
sign in but may only call `/auth/me`, `/auth/logout`, `/auth/refresh`,
`/auth/change-password` and `/auth/mfa/*`. Any other route returns 403
`password_change_required` or `mfa_enrollment_required`.

### Passwords

- The rules follow NIST SP 800-63B-4: at least `PASSWORD_MIN_LENGTH`
  characters (default 15, because there is no second factor for most
  roles) and at most 128. There are no composition rules, and any Unicode
  is allowed.
- A password is rejected if it is on the common-password blocklist
  (`app/core/data/common_passwords.txt`), is a repetitive pattern, or
  contains the user's email local part or name. These failures return 422
  `weak_password`.
- Hashing uses argon2id at the OWASP baseline of m=19 MiB, t=2, p=1, via
  pwdlib. Legacy bcrypt hashes from passlib still verify, and they are
  rehashed to argon2id at the next successful login. A legacy bcrypt hash
  refuses passwords longer than 72 bytes rather than truncating them.
- **Lockout.** After `LOCKOUT_THRESHOLD` (5) consecutive failures, the
  account locks for `LOCKOUT_BASE_MINUTES * 2^(failures-5)`, capped at
  `LOCKOUT_MAX_MINUTES` (60). A successful login resets the counter, and
  an admin can `unlock` the account. The 429 response does reveal that an
  account exists. We accept that, because a hospital directory is not
  secret and a clear message stops staff hammering a locked account.

### TOTP MFA

- Codes follow RFC 6238 (SHA-1, 6 digits, 30-second step) using pyotp. One
  step of clock drift either side is accepted. The last step used is
  stored, so a code cannot be replayed.
- Secrets are encrypted at rest with Fernet using `MFA_ENCRYPTION_KEY`,
  which is required in production. `MultiFernet` accepts comma-separated
  keys, so the key can be rotated.
- MFA is required for the roles in `MFA_REQUIRED_ROLES` (default `admin`)
  and optional for everyone else.

## Roles and the authorization matrix

There are three roles: `reception` (R), `doctor` (D) and `admin` (A).
Admin is an **account and oversight** role. It has no access to patient
clinical content (summaries, documents, clinical items, consult notes,
search, FHIR export).

**Documented exception: OPD front-desk operations.** By the owner's
decision, admin keeps access to the front-desk routes of any facility it is
assigned to, so a hospital administrator can run or cover the registration
desk and the queue:

| Route | What admin sees |
|---|---|
| `GET /departments/{id}/queue` | token, patient name, age/sex, UHID, visit reason |
| `POST /patients/duplicate-check` | candidate names, date of birth, last 4 digits of phone |
| `POST /visits`, `GET /visits/{id}`, visit status/priority/assign, CSV token import | visit records of the facility |
| `GET /visits/worklist` | the doctor worklist of the facility |

Limits that still apply: facility scoping (only facilities in the admin's
active staff assignments), no access to any clinical content listed above,
and no access to break-glass. Hospitals that do not want this can avoid assigning admin
accounts to facilities; access then returns 404 for every patient-facing route.

Every route declares exactly one action through `require_action(...)`,
defined in `app/core/authz.py`:

| Action                  | R | D | A | Routes / justification |
|-------------------------|---|---|---|------------------------|
| `patient.create`        | ✓ | ✓ |   | `POST /patients`. Registration at the desk. |
| `patient.list`          | ✓ | ✓ |   | `GET /patients`. Find a patient for check-in. |
| `patient.read`          | ✓ | ✓ |   | `GET /patients/{id}` (demographics). Consent-gated. |
| `patient.search_record` |   | ✓ |   | `POST /patients/{id}/search`. Free-text search over the full record. |
| `document.upload`       | ✓ | ✓ |   | `POST /documents`. Reception scans the papers patients bring. |
| `document.list`         | ✓ | ✓ |   | `GET /documents?patient_id=`. Audited. |
| `document.read`         | ✓ | ✓ |   | `GET /documents/{id}`, `GET /documents/{id}/file` (streams the original). Consent scope `documents_only`. |
| `document.verify`       | ✓ | ✓ |   | `POST /documents/{id}/verify`. Correct OCR fields. |
| `summary.generate`      |   | ✓ |   | `POST /patients/{id}/summary`. LLM, rate-limited. |
| `summary.read`          |   | ✓ |   | `GET /patients/{id}/summary`. Clinical content. |
| `summary.translate`     |   | ✓ |   | `GET .../summary/translated`, `.../summary/plain`. |
| `summary.evaluate`      |   | ✓ |   | Summary evaluation endpoints. |
| `evaluation.benchmark`  |   | ✓ |   | `GET /evaluation/benchmark`. Patients of the caller's facilities only; rate-limited by `RATE_LIMIT_LLM`. |
| `clinical.interactions` |   | ✓ |   | `GET /patients/{id}/interactions`. |
| `clinical.codes`        |   | ✓ |   | `GET /patients/{id}/codes`. |
| `clinical.observations` | ✓ | ✓ |   | `GET /patients/{id}/observations`. Lab and vital series for charts; reception checks what arrived. Consent scope `full_record`. |
| `summary.feedback`      |   | ✓ |   | `POST /summaries/{id}/feedback`. The reading doctor flags wrong, missing or unclear content. |
| `feedback.read`         |   |   | ✓ | `GET /admin/feedback`. Quality oversight: counts and codes only, no patient identity and no free-text notes. |
| `coding.search`         | ✓ | ✓ |   | `GET /coding/search`. Terminology lookup with no PHI. |
| `fhir.export`           |   | ✓ |   | `GET /patients/{id}/fhir`. Full-record export; reception may not export. |
| `abha.lookup`           | ✓ | ✓ |   | `GET /abha/lookup`. Registration de-duplication. Rate-limited per user and audited with the matched patient. Only patients of the caller's facilities are matched; any other id gets the mock identity. Admin gets 403, so no name leaks to a non-clinical role. |
| `consent.read`          | ✓ | ✓ |   | `GET /patients/{id}/consent`. Reception may see the status so it can ask. |
| `consent.grant`         |   | ✓ |   | `POST /patients/{id}/consent`. Recorded by the clinician, not the desk. |
| `consent.revoke`        | ✓ | ✓ |   | `DELETE /patients/{id}/consent`. Withdrawal must be as easy as giving consent (DPDP Act s.6(4)), so the desk can take it; it only narrows access. Facility-scoped. |
| `consent.notice`        | ✓ | ✓ | ✓ | `GET /consent/notice`, `GET /consent/notice.html`. The rule 3 notice in en/hi/ta/te. No patient data. |
| `data_request.create`   | ✓ |   | ✓ | `POST /patients/{id}/data-requests`. The desk logs an access, correction, erasure, grievance or nomination request after checking identity. Facility-scoped; also allowed on restricted records. |
| `data_request.list`     | ✓ |   | ✓ | `GET /patients/{id}/data-requests`, `GET /data-requests`. Requests at the user's facilities. |
| `data_request.read`     | ✓ |   | ✓ | `GET /data-requests/{id}` with its event trail. |
| `data_request.export`   | ✓ |   | ✓ | `GET /data-requests/{id}/export`, `.../export.html`. Only for a fulfilled access request. The one place admin sees record content, because the grievance officer fulfils s.11 requests; every export is audited as `data_export`. |
| `data_request.process`  |   |   | ✓ | `POST /data-requests/{id}/transition`, `POST /data-requests/{id}/notes`. The grievance officer / DPO decides requests; erasure restricts the record. |
| `retention.read`        |   |   | ✓ | `GET /admin/retention`. Policy, next-run preview, audit checkpoints. Counts only. |
| `retention.run`         |   |   | ✓ | `POST /admin/retention/run` (`dry_run` defaults to true). |
| `incident.read`         |   |   | ✓ | `GET /incidents`, `GET /incidents/{id}`, `GET /incidents/meta`, `GET /incidents/notifications-due`. |
| `incident.manage`       |   |   | ✓ | `POST /incidents`, `PATCH /incidents/{id}`. Breach register with the CERT-In and DPDP rule 7 clocks. |
| `audit.patient`         |   | ✓ | ✓ | `GET /patients/{id}/audit`. Who saw this record. |
| `audit.recent`          |   |   | ✓ | `GET /audit/recent`. Oversight across all patients. |
| `audit.verify`          |   |   | ✓ | `GET /admin/audit/verify`. Hash-chain check. |
| `triage.queue`          | ✓ | ✓ |   | `GET /triage/queue`. Queue management. |
| `triage.patient`        | ✓ | ✓ |   | `GET /patients/{id}/triage`. |
| `consult.capture`       |   | ✓ |   | `POST /patients/{id}/consult`. LLM, rate-limited. |
| `consult.read`          |   | ✓ |   | `GET /patients/{id}/consult`, `GET /consult/{id}`. Reception may not read notes. |
| `consult.verify`        |   | ✓ |   | `POST /consult/{id}/verify`. |
| `voice.transcribe`      | ✓ | ✓ |   | `POST /voice/transcribe`. Voice registration. Rate-limited. |
| `surveillance.read`     |   | ✓ | ✓ | `/surveillance/*`. Aggregated, de-identified counts. |
| `facility.read`         | ✓ | ✓ | ✓ | `GET /facilities`, `GET /facilities/{id}`, `GET /facilities/{id}/departments`. Non-admins see only facilities they are assigned to. |
| `staff.read`            | ✓ | ✓ | ✓ | `GET /staff-assignments`. Non-admins see only their own assignments. |
| `display.manage`        |   |   | ✓ | `POST`/`GET /departments/{id}/display-tokens`, `DELETE /display-tokens/{id}`. Issue and revoke waiting-room screen tokens. |
| `queue.read`            | ✓ | ✓ | ✓ | `GET /departments/{id}/queue`, `GET /departments/{id}/queue/display`. Rows carry patient names; each read is audited (`list_patients`, `resource_type=queue`). Admin: front-desk exception. |
| `visit.create`          | ✓ |   | ✓ | `POST /visits`. Issue a token. Admin: front-desk exception. |
| `visit.read`            | ✓ | ✓ | ✓ | `GET /visits/{id}`. Audited (`view_patient`, `resource_type=visit`). |
| `visit.update`          | ✓ | ✓ | ✓ | `POST /visits/{id}/status`, `/priority`, `/assign`. |
| `visit.import`          | ✓ |   | ✓ | `POST /departments/{id}/visits/import`. CSV token import. |
| `visit.worklist`        |   | ✓ | ✓ | `GET /visits/worklist`. Audited (`list_patients`, `resource_type=worklist`). |
| `patient.duplicate_check` | ✓ |   | ✓ | `POST /patients/duplicate-check`. Returns candidate names and DOB; audited (`list_patients`, `resource_type=duplicate_check`). |
| `document.processing`   | ✓ | ✓ | ✓ | `GET /documents/{id}/processing`. Job status only, no clinical content. |
| `document.reprocess`    | ✓ |   | ✓ | `POST /documents/{id}/reprocess`. |
| `jobs.read`             | ✓ |   | ✓ | `GET /jobs/documents`. Processing queue health. |
| `clinical_item.review`  | ✓ | ✓ |   | `PATCH /clinical-items/{id}`, `POST .../reject`, `POST .../reset`. Audited in the same transaction. |
| `facility.manage`       |   |   | ✓ | `POST`/`PATCH /facilities*`, `POST /facilities/{id}/departments`, `PATCH /departments/{id}`. |
| `staff.manage`          |   |   | ✓ | `POST /staff-assignments`, `DELETE /staff-assignments/{id}`. Audited (`user_role_change`, `resource_type=staff_assignment`), including admin self-assignment. |
| `users.list`            |   |   | ✓ | `GET /users` (legacy listing). |
| `admin.users`           |   |   | ✓ | `/admin/users*`. Account management. |

Public routes (no authentication): `/`, `/health`, `/health/live`,
`/health/ready`, `/auth/login`, `/auth/refresh`, `/auth/logout`,
`/display/{token}` (the display token is the credential; token labels only,
rate-limited per IP by `RATE_LIMIT_DISPLAY`), and the docs routes outside
production. Self-service routes (any signed-in user):
`/auth/me`, `/auth/change-password` and `/auth/mfa/*`.

Responses: 401 means not signed in. 403 `insufficient_role` means the role
is not allowed. Consent denials return 403 with `code: consent_required`.

### Break-glass

`?break_glass_reason=` (`emergency_care`, `patient_unconscious`,
`legal_requirement`) bypasses a missing consent for **doctors only**.
Every use is audited with `break_glass=true` and the reason. If any other
role tries, the server writes an audit row with outcome 403 and returns 403
`break_glass_forbidden`.

### Scoping hook

After the role check, `require_action` calls
`app.core.scoping.assert_patient_access(db, user, patient_id, action=...)`
whenever that module exists and the route has a `patient_id` (from the
path or the query string). This is the single place to add facility or
department scoping. It should raise `HTTPException(404)` for patients
outside the user's scope.

`assert_patient_access` now exists: it answers 404 for a **restricted**
record (an erasure request was fulfilled) for every action except the
`data_request.*` actions. The facility helpers in `app/core/scoping.py`
(`require_patient_access`, `check_patient_access`, `apply_patient_scope`)
treat restricted records the same way, so they drop out of every clinical
view and every patient list. See docs/COMPLIANCE.md.

## Administration

The first admin is created on the server:

```sh
python -m app.cli create-admin --email admin@hospital.example --name "Records Officer"
```

The password is read from stdin, or prompted twice on a TTY. Leave it
empty to have a strong one-time password generated and printed once; the
account then has `must_change_password=true`. The admin must enrol TOTP at
first sign-in. Demo seeding (`scripts/seed*.py`) refuses to run when
`ENVIRONMENT=production`.

| Method | Path                                | Effect |
|--------|-------------------------------------|--------|
| GET    | `/admin/users`                      | List accounts, without secrets or hashes. |
| POST   | `/admin/users`                      | `{email, full_name, role}`, returns `{user, temporary_password}` shown once. |
| POST   | `/admin/users/{id}/deactivate`      | Disable the account and revoke all its sessions. |
| POST   | `/admin/users/{id}/reactivate`      | Re-enable the account. |
| POST   | `/admin/users/{id}/reset-password`  | New temporary password, forces a change, revokes sessions. |
| POST   | `/admin/users/{id}/unlock`          | Clear the lockout and the failure counter. |
| POST   | `/admin/users/{id}/role`            | `{role}`; revokes sessions so the new role applies at once. |
| POST   | `/admin/users/{id}/reset-mfa`       | Remove TOTP so the user can enrol again. |
| GET    | `/admin/audit/verify`               | `{ok, checked, total_rows, first_bad_seq?, problem?}` |

Admins cannot deactivate themselves or change their own role (409
`cannot_modify_self`). The last active admin cannot be removed (409
`last_admin`). Every action writes an audit row in the same transaction.

## Rate limits

The limits are fixed-window. The default backend is
`RATE_LIMIT_BACKEND=db`: one atomic `INSERT ... ON CONFLICT DO UPDATE ...
RETURNING` per hit on the `rate_limit_hits` table, committed separately so
that a rejected request still counts. All workers and replicas share it,
and it needs no extra infrastructure. `memory` (the `limits` library) is
per process and only suitable for single-worker development. If the limiter
store itself fails, it fails open, and the failure is logged.

| Setting              | Default     | Applies to |
|----------------------|-------------|------------|
| `RATE_LIMIT_LOGIN`   | `5/minute`  | per account (email) on `/auth/login`, and per user on change-password |
| `RATE_LIMIT_LOGIN_IP`| `60/minute` | per client IP on `/auth/login`; set higher than the per-account limit because a whole OPD can share one NAT address |
| `RATE_LIMIT_REFRESH` | `30/minute` | per IP on `/auth/refresh` |
| `RATE_LIMIT_MFA`     | `5/minute`  | per account or user on TOTP login, `/auth/mfa/setup`, `/auth/mfa/verify` and `/auth/mfa/disable` |
| `RATE_LIMIT_LLM`     | `20/minute` | per user on summary generation, translation, record search, consult capture, transcription and the evaluation benchmark |
| `RATE_LIMIT_LOOKUP`  | `30/minute` | per user on `/abha/lookup` |
| `RATE_LIMIT_DISPLAY` | `120/minute` | per client IP on the public `GET /display/{token}` (a screen polling every 5 s uses 12) |

A limited request gets 429 `rate_limited` with a `Retry-After` header.
The client IP is `request.client.host`. Behind a reverse proxy, run uvicorn
with `--proxy-headers --forwarded-allow-ips=<proxy ip>` so that this is the
real client address.

## Audit trail

- **Same transaction, fail closed.** Each audit row is written in the same
  transaction as the action it describes. If the row cannot be written,
  the action rolls back and the client gets 500 `audit_unavailable`. A PHI
  read never returns data without its audit row.
- **Outcome.** Rows are written after the handler runs, using a
  function-scoped yield dependency. They record the real HTTP status
  (200/403/404/422/500), the request id, the client IP and the user agent.
- **Hash chain.** Each row stores `seq`, `prev_hash` and
  `row_hash = sha256(prev_hash | canonical(row))`. On Postgres, appends are
  serialised with `pg_advisory_xact_lock`. Run `GET /admin/audit/verify`
  or `python -m app.cli verify-audit` (exit status 1 if the chain is
  broken) to recompute it.
- **Append-only.** Migration `0004_security_hardening` installs a trigger
  that rejects UPDATE, DELETE and TRUNCATE on `audit_logs`, and revokes
  those privileges. If `DB_APP_ROLE` is set when the migration runs, that
  role gets only SELECT and INSERT on the table. Run the API as that role
  and run migrations as the owner.
- **No foreign keys.** Audit rows no longer hold foreign keys to users or
  patients, so history survives deletions.

## Uploads

- **Size.** Every request body is capped at `MAX_REQUEST_MB` (2), and
  upload routes at `MAX_UPLOAD_MB` (25) plus 1 MB of multipart overhead.
  The cap is checked on `Content-Length` and again while streaming, and
  the file is read in 1 MB chunks. Oversized requests get 413.
- **Type.** The file type is decided from its magic bytes, never from the
  client's content type. Documents may be PDF, JPEG, PNG, WebP, HEIC/HEIF,
  DICOM or UTF-8 text. Audio may be WAV, MP3, OGG, WebM, M4A, FLAC, AAC or
  AMR. Anything else gets 415 `unsupported_file_type`. The sniffed MIME
  type is what gets stored.
- **Filenames.** Path components and control characters are stripped,
  unsafe characters are replaced with `_`, and names are capped at 120
  characters.
- **Malware.** With `CLAMAV_HOST` set, every upload is streamed to clamd
  over `INSTREAM` using `clamav-client`. If it finds something, the upload
  gets 422 `malware_detected`. If the scanner errors or cannot be reached,
  the upload gets 503 `scan_unavailable`. Nothing is stored in either case.
  Production refuses to start unless either `CLAMAV_HOST` or
  `UPLOAD_SCAN=off` is set explicitly.

## Production guard

At startup with `ENVIRONMENT=production`, the app refuses to start and
lists every problem if any of these hold:

- the JWT secret is the default or shorter than 32 bytes;
- the S3 keys are the defaults;
- `ALLOW_STUB=true`, or stub mode would activate;
- consent enforcement is not `enforce`;
- CORS allows `*`;
- there is no malware-scan decision;
- `MFA_ENCRYPTION_KEY` is missing;
- `COOKIE_SECURE=false`;
- an unknown rate-limit backend is configured.

In production, `/docs`, `/redoc` and `/openapi.json` are disabled. Stub
mode is never enabled implicitly when `ALLOW_STUB` is false, which is the
default in production; in that case LLM and transcription calls fail with
503 rather than returning synthetic data.

Health checks: `/health/live` is a process check. `/health/ready` checks
the database with `SELECT 1` and compares `alembic_version` with the
migration head, returning 503 with `{checks:{database,migrations}}` if
either fails.

## Logging

Logs are JSON (structlog) in production and readable console output in
development. Every line carries the `request_id`, which is also returned
as `X-Request-ID`.

An allow-list processor drops every key that is not known to be safe.
Message text has emails, ABHA numbers and addresses, Aadhaar-like and
phone numbers, and long digit runs masked. Exceptions are logged only as
type and location, never their message, because database errors carry row
values. The uvicorn access log is replaced by one that logs the route
template, not the URL, so query strings never reach the logs.
`tests/test_logging_redaction.py` drives real requests carrying a patient's
name, phone number, ABHA id and complaint through the app and asserts that
none of them reach the logs.
