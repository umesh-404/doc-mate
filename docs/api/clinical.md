# Clinical API: document files, observations, search, feedback and displays

These endpoints were added for the doctor and reception screens. The
conventions in `platform.md` apply: errors are
`{"detail": {"code": "...", "message": "..."}}`, and anything outside the
caller's facilities answers **404**. Every route's action is listed in the
role matrix in `auth-admin.md`.

## `GET /documents/{document_id}/file` (reception, doctor)

Streams the original uploaded bytes. Action `document.read`. The patient is
resolved through the document for the facility scope and the consent gate
(scope `documents_only`), and each read is audited as `view_document` with
`resource_type=document_file`.

| Header | Value |
|---|---|
| `Content-Type` | The type sniffed at upload (`application/pdf`, `image/jpeg`, `image/png`, `image/webp`, `image/heic`, `text/plain`). Any other stored type, such as DICOM, is sent as `application/octet-stream`. |
| `Content-Disposition` | `inline; filename="<safe ascii>"; filename*=UTF-8''<encoded>`. It is `attachment` for types not served inline. Quotes, control characters and other unsafe characters are replaced, so the header cannot be split. |
| `Content-Length` | The object size reported by storage, when known. |
| `Cache-Control` | `no-store` |
| `X-Content-Type-Options` | `nosniff` |

The route is a sync handler, so FastAPI runs it and the S3 `GetObject` in the
threadpool. The body is never read into memory: botocore's
`StreamingBody.iter_chunks(64 KiB)` feeds a `StreamingResponse`, and Starlette
iterates sync iterators in the threadpool too. The body is closed when the
stream ends, and a background task closes it again if the client disconnects.
The audit row is committed before the first byte is sent.

Errors: `document_not_found` (404), `document_file_missing` (404, no storage
key or the object is gone) and `storage_unavailable` (502).

## `GET /patients/{patient_id}/observations?label=&limit=200` (reception, doctor)

Action `clinical.observations`. Consent scope `full_record`, audited as
`view_clinical_data` with `resource_type=observations`.

Returns the patient's `ClinicalItem` rows of kind `observation`, never
`rejected` ones. Unverified items are included with `verified: false`, so the
UI can mark them. Results are sorted by label (case-insensitive), then by
`effective_date` ascending, with undated items last. `label` filters by a
case-insensitive exact match. `limit` is 1 to 1000 and defaults to 200.

```json
[{
  "id": "...", "label": "HbA1c", "value": "8.2", "value_num": 8.2, "unit": "%",
  "effective_date": "2026-06-01",
  "reference_range": {"low": 4.0, "high": 5.6, "text": "4.0-5.6", "source": "report"},
  "flag": "H", "verified": true, "review_status": "verified", "confidence": 0.93,
  "source_document_id": "...",
  "citation": {"page": 1, "bbox": [0.1, 0.2, 0.5, 0.25], "quote": "HbA1c 8.2 %"}
}]
```

`value_num`, `reference_range`, `flag` and `citation` come from the optional
`ClinicalItem.data` keys the extraction layer writes. Missing or malformed
values come back as `null` and are never an error. `reference_range.source` is
`report` (printed on the document) or `typical` (from the lab-defaults table;
the UI must label it). `flag` is `H`, `L`, `N` or `A` (abnormal, no direction).

## `GET /patients?q=&limit=&offset=` (reception, doctor)

The response is still a list of patients. `q` matches the name as a
case-insensitive substring (`%` and `_` are literal), or the UHID, phone
number or ABHA id exactly. The results are facility-scoped. The
**`X-Total-Count`** header carries the number of matches before
`limit`/`offset`, and CORS exposes it to the browser.

## Summary feedback

### `POST /summaries/{summary_id}/feedback` (doctor)

Action `summary.feedback`. The route is scoped through the summary's patient
and audited as `summary_feedback`; the audit row commits with the feedback.

```json
{"section_key": "medications", "item_index": 0, "kind": "wrong", "note": "Dose is 1 g, not 500 mg"}
```

- `section_key` is `[a-z0-9_]{1,64}` and must be a section of that summary
  (otherwise 422 `unknown_section`).
- `item_index` is optional. When given, it must exist in that section
  (otherwise 422 `unknown_item`).
- `kind` is `wrong`, `missing`, `unclear` or `helpful`.
- `note` is optional, up to 500 characters.

Returns `201 {"id", "created_at"}`.

### `GET /admin/feedback?since=&facility_id=` (admin)

Action `feedback.read`, audited as `view_feedback`. `since` defaults to 30
days ago.

```json
{
  "since": "...", "facility_id": null, "total": 4,
  "by_kind": {"wrong": 1, "missing": 1, "unclear": 0, "helpful": 2},
  "by_section": [{"section_key": "medications", "total": 2, "by_kind": {...}}],
  "latest": [{"id": "...", "created_at": "...", "summary_id": "...", "facility_id": "...",
              "section_key": "medications", "item_index": 0, "kind": "wrong", "has_note": true}]
}
```

`latest` holds the newest 50 rows. Admin is not a clinical role, so the report
carries no patient names or ids and no note text, because a note can contain
clinical content. Only `has_note` says whether a note exists.

## Waiting-room display tokens

A TV in the waiting hall cannot sign in, so an admin issues it a token.

| Method | Path | Role | Result |
|---|---|---|---|
| POST | `/departments/{department_id}/display-tokens` | admin | Body `{label?, expires_in_days?: 1..365 = 30}`. Returns `201 {id, token, url_path: "/display/<token>", expires_at, label}`. The token is shown only once. |
| GET | `/departments/{department_id}/display-tokens` | admin | `[{id, department_id, label, created_at, expires_at, revoked_at, active}]`, never the token. |
| DELETE | `/display-tokens/{token_id}` | admin | `204`. Idempotent; the screen gets 404 on its next poll. |
| GET | `/display/{token}` | **public** | `{department: {name}, now_serving: [label...], next: [label...], updated_at}` |

- Action `display.manage` for the admin routes; create, list and revoke are
  audited (`display_token_create`, `list_display_tokens`,
  `display_token_revoke`).
- Tokens are 32 bytes from Python's `secrets` module, URL-safe base64 (43
  characters). Only their SHA-256 is stored, the same way as refresh tokens.
- `GET /display/{token}` is in `PUBLIC_PATHS`, because the token is the
  credential. It returns token labels only, never names, complaints or triage
  scores. It is rate-limited per client IP by `RATE_LIMIT_DISPLAY` (default
  `120/minute`; a screen polling every 5 seconds uses 12) and answers
  `Cache-Control: no-store`. Unknown, revoked and expired tokens, and inactive
  departments or facilities, all get the same 404 `display_token_invalid`.
- The access log records the route template (`/display/{token}`), so tokens
  never reach the logs. `Referrer-Policy: no-referrer` keeps the token out of
  outgoing referrers.

## Translated and plain-language summaries (changed)

`GET /patients/{id}/summary/translated` and `/summary/plain` now cache their
output in the `summary_view_cache` table, keyed by `(summary_id, language,
mode)`, so every API worker and replica shares it. A summary is immutable, so
an entry never goes stale, and it is deleted with its summary. An entry
computed in stub mode is recomputed once a real provider is configured.

These GET routes still never write a summary. The cache row is their only
write: an upsert committed together with the route's audit row.

## Consult capture and verify (changed)

`POST /patients/{id}/consult` and `POST /consult/{id}/verify` now write their
audit rows (`capture_consult`, `verify_consult`) in the same transaction as
the drafted note or the accepted items. If the audit row cannot be written,
the content rolls back and the client gets 500 `audit_unavailable`. Both
routes are now facility-scoped as well.
