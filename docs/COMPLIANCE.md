# Compliance: obligations and the features that cover them

This document maps the legal obligations that apply to a government hospital
OPD running Doc-mate onto the features that support them, and lists what the
hospital must still do itself. The hospital (or the state health department)
is the **Data Fiduciary** under the Digital Personal Data Protection Act,
2023. Doc-mate, and the cloud and AI services it uses, are **Data
Processors** acting under contract.

> **Not legal advice.** This is engineering guidance written for the
> hospital's legal team. Where the law is unsettled, or where two laws pull
> in different directions, the software takes the conservative path and the
> reasoning is written down here so counsel can confirm or change it.

## How the facts were checked

The official sources (meity.gov.in, egazette.gov.in, indiacode.nic.in,
pib.gov.in, cert-in.org.in, nmc.org.in) could not be reached from the build
environment: the network proxy refused them. Each fact below was checked
through web search against at least one reachable secondary source (law-firm
notes, legal databases, PRS India, DSCI, news reports), as of 22 December
2026. The **Status** column says how firm each fact is:

- **Confirmed (secondary)**: several independent secondary sources agree.
- **Single source**: only one reachable source says so.
- **Unconfirmed**: sources disagree, or only proposals were found.

Before go-live, counsel should check each row against the Gazette text.

| # | Fact | Source used | Status |
|---|---|---|---|
| F1 | DPDP Rules 2025 notified 13 November 2025 (G.S.R. 846(E)); PIB published on 14 November 2025. | Mondaq, Bar & Bench, India Briefing, PIB backgrounder (via search) | Confirmed (secondary) |
| F2 | Phased commencement: Board provisions at once; Consent Manager rules at 12 months (13 Nov 2026); rules 3, 5-16, 22 and 23 (notice, security, breach, retention, children, rights, grievance) at 18 months, **13 May 2027**. | Mondaq, DSCI Insight Brief, EY | Confirmed (secondary) |
| F3 | MeitY consulted in January 2026 on cutting the 18 months to 12 for Significant Data Fiduciaries; no notified amendment found as of December 2026. | Business Standard, S.S. Rana, Legal500 | Unconfirmed (proposal only) |
| F4 | Act ss.11-14: access to information (s.11); correction, completion, updating and erasure (s.12); grievance redressal (s.13); nomination (s.14). | India Code listing; Taxmann; DPDPA commentary | Confirmed (secondary) |
| F5 | s.8(7): erase when consent is withdrawn or the purpose is no longer served, **unless retention is necessary for compliance with any law**. | Taxmann, KPMG roadmap, Mondaq | Confirmed (secondary) |
| F6 | Rule 14: publish how to exercise rights; grievance responses within a reasonable period **not exceeding 90 days** (rule 14(3)); nomination (rule 14(4)). No number for other rights requests. | Grant Thornton, SFLC.in, SCC Online | Confirmed (secondary) |
| F7 | Rule 3 notice: stands on its own; itemised description of the personal data; specified purposes; description of the goods/services/uses enabled; how to withdraw consent, exercise rights and complain to the Board. Notice in English or an Eighth Schedule language (s.5(3)). | Taxmann, Nishith Desai, DSCI notice guidance | Confirmed (secondary) for the itemised parts; withdrawal/complaint wording: single source |
| F8 | Rule 7 breach: intimate the Board **without delay**, detailed report **within 72 hours** of becoming aware (extendable by the Board); inform each affected principal without delay. | Mondaq, Taxmann, Bar & Bench | Confirmed (secondary) |
| F9 | Rule 6: reasonable security safeguards incl. logging and monitoring, and logs kept to detect and investigate breaches; rule 8(3) one-year retention of personal data, traffic data and logs. Scope of rule 8(3) is debated. | DSCI, Bar & Bench, Taxguru | Confirmed that one year appears; scope unconfirmed |
| F10 | Rule 8 Third Schedule erasure periods (3 years of inactivity, 48-hour advance notice) apply to large e-commerce, gaming and social-media fiduciaries, not to hospitals. | Taxmann, Bar & Bench | Confirmed (secondary) |
| F11 | Children (s.9, rule 10): verifiable parental consent. Rule 12 with the Fourth Schedule exempts clinical establishments, mental-health establishments and healthcare professionals, to the extent needed to provide health services. | DSCI FAQ, Storyboard18, SCC Online | Confirmed (secondary); the rule number of the exemption differs between sources |
| F12 | CERT-In Directions, 28 April 2022 (s.70B(6) IT Act): report listed incidents **within 6 hours** of noticing them; keep ICT logs for a **rolling 180 days within India**. In force from late June 2022. | PIB release 1820904, Internet Society brief, Linklaters, Nishith Desai | Confirmed (secondary) |
| F13 | CERT-In contacts: incident@cert-in.org.in, phone 1800-11-4949, fax 1800-11-6969; an older form lists fax +91-11-24368546. | Vikaspedia, several CSIRT forms | Email and phone confirmed (secondary); fax unconfirmed |
| F14 | IMC (Professional Conduct, Etiquette and Ethics) Regulations 2002, reg. 1.3.1: medical records of **indoor** patients kept **3 years** from the start of treatment. | Indian Kanoon text, CAHO guidance | Single source for the exact text |
| F15 | NMC Registered Medical Practitioner (Professional Conduct) Regulations 2023 were gazetted 2 Aug 2023 and held in abeyance on 23 Aug 2023; the 2002 regulations apply. The 2022 draft would have covered OPD records for 3 years from the last contact. | Medical Dialogues, ThePrint, Tribune | Confirmed (secondary) |
| F16 | Clinical Establishments (Central Government) Rules 2012, rule 9(iv): maintain and provide EMR/EHR of every patient. No retention period found in the rule. | Indian Kanoon, Taxmann | Single source |
| F17 | ABDM: NHA consulted on a health-data retention policy (proposal of 10 years for some categories); the Health Data Management Policy final text on erasure was not found. | The Wire, DataGuidance | Unconfirmed |
| F18 | Data Protection Board portal: dpbi.gov.in. Principals complain after using the fiduciary's grievance process. | KS&K, PIB document, several commentaries | Portal address confirmed (secondary); whether it accepts complaints now: unconfirmed |
| F19 | S3 DeleteObject on a versioning-enabled bucket adds a delete marker; non-current versions go only through lifecycle expiration. | AWS S3 user guide ("Working with delete markers", "Deleting object versions") | Confirmed (official docs) |

**Note on "3 years for OPD records".** The commonly quoted 3-year rule
(F14) speaks of indoor patients. No in-force national rule fixing a period
for OPD records was found (F15, F16). Doc-mate therefore treats 3 years from
last contact as the **minimum** default for OPD records and documents, and
makes it configurable. State rules, NABH standards, medico-legal cases and
records of minors commonly require longer; the hospital must set the value.

## Obligations map

| Obligation | Source | Feature in Doc-mate | Hospital must still |
|---|---|---|---|
| Notice before consent, itemised, in a language the patient reads | Act s.5; rule 3 (F7) | `GET /consent/notice?lang=en|hi|ta|te` and the printable `notice.html`: itemised data, five separate purposes, processors, withdrawal, rights, grievance officer, Board. Consent rows store `notice_version`, `notice_language`, `purposes`, `consenting_party`. | Have the hi/ta/te texts reviewed by a professional translator (they are drafts and print a banner saying so). Fill `GRIEVANCE_OFFICER_*`. Put the notice on the website/app (rule 14(1)). |
| Consent: free, specific, itemised; withdrawal as easy as giving | Act s.6(1), 6(4) | Consent per purpose; reception may record a withdrawal at the desk (`consent.revoke` now R+D), effective immediately, channel recorded. | Decide which purposes are consent-based and which rely on legitimate use (s.7(f)-(i), medical emergency, health services by the State). |
| Children and persons with disability | s.9; rule 10; rule 12 + Fourth Schedule (F11) | `consenting_party` = parent/guardian on consent and `requester_relationship` on requests. Health-service processing relies on the Fourth Schedule exemption. | Confirm with counsel the exemption covers each purpose (it does not obviously cover `quality_review`). |
| Right of access (summary of data, processing, sharing) | s.11 (F4) | Access request: fulfilled requests export JSON and a printable page (summary, documents, clinical items, consents, processors, access history). Audited as `data_export`. | Decide how the copy is handed over (printed at the desk, never e-mailed unencrypted). |
| Correction, completion, updating | s.12(1)-(2) | Correction request links to items corrected through `PATCH /clinical-items/{id}`, which keeps the machine original, the editor and the reason. | Clinical corrections need a clinician's judgement; set a desk procedure. |
| Erasure, subject to retention required by law | s.8(7), s.12(3) (F5) | Erasure restricts the record (404 on every clinical view, gone from lists and queues), purges derived data at once, withdraws consent, and schedules the hard purge at `retention_until`. See "Erasure versus medical-record retention". | Explain to the patient, in the reply, what is kept, why and until when. |
| Grievance redressal within 90 days | s.13; rule 14(3) (F6) | Grievance requests are due 90 days after receipt (configurable down, never up); the admin work queue sorts by due date and flags overdue. | Appoint and publish the grievance officer / DPO contact. |
| Nomination | s.14; rule 14(4) | Nomination request records the nominee; the latest fulfilled one is in the access export. | Decide the proof required from a nominee acting after death or incapacity. |
| Response time for other rights | Rules give no number (F6) | `DATA_REQUEST_DUE_DAYS`, default 30, capped at 90. | Set and publish the hospital's own timeline. |
| Reasonable security safeguards and logs | s.8(5); rule 6 (F9) | Existing: RBAC, facility scoping, MFA, encryption in transit, hash-chained append-only audit log. New: audit retention never under 365 days (code and database trigger). | Encryption at rest, VAPT, access reviews (RUNBOOK sections 7 and 11). |
| Breach intimation to the Board and principals | s.8(6); rule 7 (F8) | Incident register: `personal_data_breach` starts the Board intimation (without delay), the 72-hour report clock and principal notification; `GET /incidents/notifications-due`. | File the reports (portal F18), approve the notice text to principals. |
| CERT-In 6-hour report | CERT-In Directions 2022 (F12) | Every incident gets `cert_in_due_at` = detected + 6 h; overdue shown in red. Categories follow Annexure I. | Designate the CERT-In point of contact (RUNBOOK section 1). |
| CERT-In 180-day logs in India | CERT-In Directions 2022 (F12) | Audit trail ≥ 365 days; `RETENTION_APP_LOG_DAYS` ≥ 180 documented for the log shipper (OpenObserve keeps 400 days, in India). | Keep the log store in India. |
| Medical-record retention | IMC Regs 2002 reg. 1.3.1 (F14); CE Rules 2012 rule 9 (F16); state rules | `RETENTION_OPD_YEARS`, `RETENTION_DOCUMENT_YEARS` (default 3, from last contact); `legal_hold` for medico-legal cases. Inactive records are not purged unless `RETENTION_PURGE_INACTIVE=true`. | Set the periods per state/NABH policy and a records-committee procedure for destruction. |
| Processor contracts | s.8(2) | Processors named in the notice and the access export. | Sign DPAs with the VPS/object store, Google Cloud (Vertex AI, asia-south1), Sarvam AI and the SMTP provider; confirm no training on hospital data and in-India processing. |
| DPIA and audit | s.10 (Significant Data Fiduciaries only) | Data flows are documented (docs/LLM.md, docs/DEPLOYMENT.md). | If the state notifies the hospital or programme as an SDF: appoint a DPO in India, run an annual DPIA and independent audit. Even if not, a DPIA is good practice for AI-assisted processing of health data. |
| ABDM flows | ABDM HDM Policy (F17) | FHIR export and ABHA linking are consent-gated; the `abdm_linking` purpose is separate and opt-in. | Follow ABDM consent artefacts for HIE-CM exchange when integrated. |

## Erasure versus medical-record retention

**The conflict.** A patient may ask for erasure (s.12(3)) or withdraw consent
(s.6(4)), and s.8(7) then requires erasure. But a hospital must keep medical
records for a period set by medical-council regulations, clinical
establishment rules, state rules and limitation periods for negligence
claims. s.8(7) itself excepts retention "necessary for compliance with any
law".

**What Doc-mate does (conservative reading).**

1. *Keep only what the law requires, and only for that.* The original
   documents, the reviewed clinical items, the consult notes and the visit
   history are the medical record; they are kept until `retention_until`
   (last contact + the longest applicable period). Everything else derived
   from them for convenience (search chunks and embeddings, AI summaries
   and translations, evaluations, feedback, cached OCR text) is deleted at
   once, because no law requires it.
2. *Stop using it.* The record is restricted: every clinical route answers
   404, as for a patient that does not exist; it disappears from patient
   search, lists and queues, and consent is withdrawn. Only the data-rights
   routes can still find it, so the patient can complain or ask again.
3. *Delete it when retention ends.* The daily retention job deletes the rows
   and the object-storage files. A `legal_hold` (medico-legal case, court
   order) stops this until an admin lifts it.
4. *Keep evidence of the erasure, not of the person.* The request row and
   its event trail remain, but the purge blanks the requester's name,
   contact and free text; only an opaque patient id is kept. Audit rows keep
   ids only, never content.

**Why not delete at once?** Deleting a record the law requires the hospital
to keep exposes the hospital (and the treating doctors) in later disputes,
and s.8(7) does not require it. **Why not just ignore the request?** s.8(7)
limits the exception to what is *necessary* for compliance, so data kept
for convenience must go, and the retained record may not be used for the
purposes consent was withdrawn from.

**Questions for counsel:** the applicable state retention rule; whether
3 years from last contact is enough for OPD records given the limitation
period for consumer complaints; whether restriction must also cover the
hospital's other systems (HMIS, lab); the text of the reply to the patient.

## Retention engine

| Record class | Default | Source | Enforced by |
|---|---|---|---|
| OPD record | 3 years from last contact | F14 (minimum; set per state) | retention job, for restricted records (inactive ones only if enabled) |
| Documents and files | 3 years from last contact | part of the record | retention job (object storage first) |
| Derived data | deleted at erasure | s.8(7) | erasure |
| Audit log | 1461 days, never below 365 | rules 6 and 8(3) (F9), CERT-In (F12) | retention job with checkpoints; database trigger |
| Application logs | 180 days minimum (400 configured in OpenObserve) | CERT-In (F12) | log shipper (not the database) |
| Backups | pgBackRest 2 full cycles local, 5 offsite; object versions per lifecycle | RUNBOOK section 5 | operations |

**Backups.** A purge removes data from the live system only. Purged records
remain in database backups and in object versions until those expire. The
hospital's notice should say so. After any restore, run
`python -m app.cli retention` before reopening the service, so expired
records do not come back. The documents bucket is versioned and the offsite
sync keeps deleted objects under `deleted/<date>/` (RUNBOOK section 5): add a
lifecycle rule with **NoncurrentVersionExpiration** on the primary bucket, no
longer than the backup retention, or purged files survive indefinitely (F19).
The offsite `deleted/<date>/` folders are purged by `objects-sync.sh` after
`DELETED_RETENTION_DAYS` (default 35).

**The daily job.** Procrastinate task `docmate.retention_purge`, periodic at
02:17 on the `maintenance` queue. Run it by hand with
`python -m app.cli retention [--dry-run]` or from the admin screen
(`POST /admin/retention/run`, dry run by default).

### Audit-log purge without breaking the hash chain

The audit log is append-only and hash-chained: each row stores
`prev_hash` and `row_hash = sha256(prev_hash | canonical(row))`. Deleting old
rows would normally break verification. The purge keeps it verifiable:

1. Rows older than the audit period are grouped into contiguous `seq` runs.
   The newest row is never purged, so the chain always has a live head.
2. Each run is written to object storage as JSONL
   (`audit-archive/<from>-<through>.jsonl`, canonical fields plus both
   hashes) when `AUDIT_ARCHIVE_BEFORE_PURGE=true` (default).
3. An `audit_checkpoints` row records `from_seq`, `through_seq`,
   `anchor_before` (the `prev_hash` of the first purged row),
   `anchor_after` (the `row_hash` of the last), the row count and a digest
   over all purged hashes. Checkpoints are chained to each other
   (`prev_checkpoint_hash` → `checkpoint_hash`).
4. On Postgres, a trigger checks each checkpoint against the live rows
   before insert and forbids any later update or delete. The rows are then
   deleted through `audit_logs_purge_range()` (SECURITY DEFINER, owned by the
   migration role). The `audit_logs` trigger allows a delete only from that
   function, only for rows covered by a checkpoint, and only if older than
   365 days. A direct `DELETE` is still refused, even with the session flag
   set. The application role may only execute the function.
5. An `audit_purge` audit row records the range and count.

`GET /admin/audit/verify` (and `python -m app.cli verify-audit`) walk the
remaining rows; at a gap they accept only a run of checkpoints that starts
exactly at the expected `seq` with `anchor_before` equal to the hash reached
so far, and whose `anchor_after` is the next row's `prev_hash`. Any edit to a
surviving row, a forged checkpoint, or a gap with no checkpoint still fails.
To prove what a purged range contained, recompute the digest from the
archived JSONL and compare it with the checkpoint. For outside assurance,
the DPO can record each `checkpoint_hash` in the hospital's records register.

## Data-principal requests: workflow

1. The patient (or parent, guardian or nominee) asks at the registration
   desk. Reception checks identity and records **how** (photo ID in person,
   ABHA OTP, registered-phone OTP, guardian or nominee proof). ID numbers
   are never stored.
2. Reception logs the request from the patient record: kind, the
   requester's details, and what was asked. The due date is set.
3. The grievance officer (admin role) opens **Data requests**, moves it to
   *in review*, and decides:
   - *access*: fulfil; print the export or hand over the JSON;
   - *correction*: a clinician corrects the items on the review screen;
     fulfil, naming the corrected items;
   - *erasure*: fulfil (optionally with a legal hold): the record is
     restricted at once and purged at the end of retention;
   - *grievance*: fulfil with the resolution text;
   - *nomination*: fulfil to record the nominee;
   - or *reject* with the reason the patient will be told.
4. Every step appends an event and an audit row.

## Breach and incident workflow

See RUNBOOK section 8 for the procedure and contacts. In the application:
**Incidents** (admin) records the incident with `detected_at`; the CERT-In,
Board and principal obligations appear with their due times on the
notifications-due list until the admin records each report. Closing an
incident clears it from the list but keeps the record and its event trail.

## Organisational items the hospital must complete

1. Appoint the grievance officer (and a DPO in India if designated an SDF);
   set `GRIEVANCE_OFFICER_NAME/EMAIL/PHONE`; publish them on the website.
2. Approve the notice text; get the Hindi, Tamil and Telugu notices reviewed
   by a professional medical-legal translator; set `CONSENT_NOTICE_VERSION`.
3. Decide the legal basis per purpose (consent or legitimate use).
4. Sign processor contracts (DPAs): hosting/VPS, object storage, Google
   Cloud (Vertex AI in asia-south1), Sarvam AI, SMTP; confirm in-India
   processing and no model training on hospital data.
5. Set retention periods per state rules and NABH; set up the records
   committee that approves destruction; configure the bucket lifecycle rules
   above.
6. Designate the CERT-In point of contact; rehearse the incident procedure.
7. Run a DPIA for AI-assisted processing (mandatory if SDF, advisable in any
   case), and keep it with the evidence pack (RUNBOOK section 11).
8. Train desk staff on identity checks and the request form.
9. Track the open points: rule 8(3) scope (F9), the shortened timeline
   proposal (F3), the ABDM retention policy (F17), the state record rules.
