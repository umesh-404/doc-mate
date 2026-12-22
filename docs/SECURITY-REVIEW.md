# Security review (wave 3)

Date: 2026-12-22. Base: `main-iedi6g` at `61ae739`.
Follow-up on `85df012`: residual items 3 to 6 fixed (SR-15 to SR-18).

## Scope

The merged application: the FastAPI backend (`backend/app`), the Next.js 16
frontend (`frontend/`), the production stack (`deploy/`) and the GitHub
Actions workflows (`.github/workflows/`). The review covered:

- authorisation: IDOR on every id-taking route, facility scoping, the role matrix and the public display route;
- authentication: sessions, refresh rotation, CSRF, cookies, MFA, lockout and the admin CLI;
- uploads and file serving;
- injection: SQL, LLM prompts, logs and headers;
- egress and the residency guard;
- rate limits and expensive endpoints;
- secrets and logging;
- the frontend: XSS sinks, redirects, CSP, the offline cache and the service worker;
- the edge (Caddy), compose hardening, container users, backups and CI.

Out of scope: a live penetration test of a deployed stack, the LLM vendors
themselves, and host hardening beyond reading `deploy/host/`.

## Method

1. Every route was listed with its guards from the running app
   (`fastapi.routing.iter_route_contexts`). For each route, the guards were
   checked: role, facility scope, consent and audit.
2. Each handler that takes an id was read to see how that id reaches a
   patient, and whether the patient's facility is checked.
3. For each suspected issue a failing test or a concrete reproduction came
   first. Then came the fix. The test is kept in
   `backend/tests/test_security_review.py` (ids SR-nn) or
   `frontend/tests/unit/safe-next.test.ts`.
4. Library behaviour was checked against installed source or official
   artefacts, not memory:
   - uvicorn 0.58 `ProxyHeadersMiddleware`: it takes the rightmost untrusted `X-Forwarded-For` entry;
   - PyMuPDF 1.28.2 page geometry;
   - Caddy v2.11.0 `modules/logging/filters.go` for `multi_regexp`;
   - the `caddy:2.11.9-alpine` image, used to adapt and run the new log filter;
   - `docker compose config` for the compose file.

   The `caddyserver.com` docs were not reachable from this environment.
5. Anything that could not be shown is marked **unverified**. It is not
   counted as a finding.

## Findings

Severity is for this deployment, where the data is health data under the DPDP Act.

| Id | Severity | Component | Finding | Status | Test |
|---|---|---|---|---|---|
| SR-01 | High | `POST`/`DELETE /patients/{id}/consent` | No facility scope. A doctor could record or revoke consent for a patient at any hospital. A revoke blocks that patient's care elsewhere. | Fixed | `test_sr01_*` |
| SR-02 | High | `POST /patients/{id}/summary/evaluate` | No facility scope. The response `details` carries summary lines and missed facts (clinical text) of any hospital's patient. | Fixed | `test_sr02_*` |
| SR-03 | High | `GET /evaluation/benchmark` | Swept every patient in the database and returned names and ids across all hospitals. It also had no rate limit (a full re-score per call). | Fixed: scoped to the caller's facilities, `RATE_LIMIT_LLM` per user | `test_sr03_*` |
| SR-04 | Medium | `PATCH /clinical-items/{id}`, `/reject`, `/reset` | Allowed `admin`, a non-clinical role that can assign itself to any facility. Item changes wrote no audit row. | Fixed: reception and doctor only; audited in the same transaction (`verify_items`, `details.kind`) | `test_sr04_*` |
| SR-05 | Medium | `GET /abha/lookup` | Matched patients at every hospital and returned name, gender and birth year. This bypasses the rule in `duplicate-check` that hides other hospitals' patients. | Fixed: only in-scope patients match | `test_sr05_*` |
| SR-06 | Medium | `app/llm/pdf.py` (worker) | A PDF of under 1 KB can declare a 14400 x 14400 pt page with no text layer. Rendering it at 150 dpi asks for about 2.7 GB per page (12 pages per document, worker limit 6 GB). The result is an OOM kill and a retry loop. | Fixed: render scale capped at 16 MP and 6000 px per side | `test_sr06_*` |
| SR-07 | Low | `POST /auth/login` (CSRF exempt) | Accepts a form-encoded post, so another site can submit a login with the attacker's credentials (login CSRF). Confirmed server-side: a foreign-Origin form post got 200 with `Set-Cookie`. **Unverified**: whether each browser stores those SameSite=Lax cookies from a cross-site top-level POST. | Fixed: foreign `Origin` or `Sec-Fetch-Site: cross-site/same-site` gets 403 `csrf_failed` | `test_sr07_*` |
| SR-08 | Low | `POST /visits`, `POST /visits/{id}/assign` | A visit (patient name and complaint) could be assigned to a doctor of another hospital. | Fixed: the doctor needs an active assignment at the visit's facility | `test_sr08_*` |
| SR-09 | Low | `POST /patients` `preferred_language` | Free text, copied into the summary prompt. It was bounded only by the 16-character column on Postgres (500 on overflow) and was unbounded on SQLite. | Fixed: language-tag pattern on create | `test_sr09_*` |
| SR-10 | Low | LLM extraction and summary prompts | Document text sat in the user turn with no instruction that it is untrusted. Existing controls held: the output is schema-validated, summary citations are filtered to the patient's own document ids, and only human-verified items reach a summary. | Hardened: both system prompts mark the content as data. Model compliance is **unverified** (no live model call). | `test_sr10_*` |
| SR-11 | Low | Caddy access log | Waiting-room display tokens (30 to 365 day credentials) were logged in the path of `/display/<token>` and `/api/display/<token>`, and shipped to OpenObserve (400 days). | Fixed: `multi_regexp` masks them. Verified by running `caddy:2.11.9-alpine` with the filter. | Manual (see Method) |
| SR-12 | Low | `deploy/compose.prod.yml` | The internet-facing Caddy was on the `obs` network, reaching Valkey (no auth), GlitchTip's Postgres, cAdvisor (privileged) and the exporters. | Fixed: a new internal `edge-metrics` network holds only Caddy and the collector | `docker compose config` |
| SR-13 | Medium | Frontend login `next=` | `safeNext` accepted `/\evil.example` and `/<TAB>/evil.example`. Browsers resolve both to `//evil.example`, an open redirect after sign-in. | Fixed: resolved with `URL` and kept only on the same origin | `safe-next.test.ts` |
| SR-14 | Info | Caddy CSP for the web app | `object-src 'none'` blocks the source viewer's `<object data="blob:...">` PDF view in production. | Fixed: `object-src blob:`, now in the app's own policy (SR-16). Chromium loads the blob PDF with no violation. | `csp.spec.ts` |
| SR-15 | Medium | `POST /documents` `encounter_id` | Not checked. Confirmed: a reception user uploaded a document for patient A filed under patient B's encounter, at the same or another hospital (201). The FHIR export then names B's encounter as the document's context. An unknown id failed on the foreign key on Postgres only after the object was stored. | Fixed: the encounter must exist and belong to the patient, else 422 `invalid_encounter`, checked before storage | `test_sr15_*` |
| SR-16 | Low | Web CSP | `script-src 'unsafe-inline'`: any HTML injection could run script. | Fixed: per-request nonce from `frontend/proxy.ts` (`lib/csp.ts`), `'strict-dynamic'`, no `'unsafe-inline'` script | `csp.test.ts`, `csp.spec.ts` |
| SR-17 | Low | `POST /auth/mfa/setup` | No re-authentication: a stolen live session could enrol the attacker's authenticator. | Fixed: `{password}` required; 401 `invalid_credentials` is audited. Disable already needed password and code. | `test_mfa_setup_requires_*`, smoke `MFA setup asks for the password` |
| SR-18 | Low | `deploy/compose.prod.yml` | The api had direct internet egress through `edge`; the worker through `egress`. | Fixed: both are on internal networks only and leave through an allow-listing Squid proxy | Local stack test (see below) |

Controls checked and found sound (with tests where cheap):
- CSRF covers multipart uploads (`test_csrf_applies_to_cookie_authenticated_multipart_uploads`).
- Display tokens never reach the app log (`test_display_token_never_reaches_the_app_log`).
- Refresh rotation with reuse revocation.
- Session-bound CSRF HMAC.
- Lockout before password verification.
- TOTP replay protection.
- Setup mode.
- Magic-byte sniffing, with SVG and HTML stored and served as `text/plain` plus `nosniff`.
- `Content-Disposition` sanitising.
- Server-generated storage keys.
- No raw SQL built from input.
- The residency guard (all URLs are operator config, not user input).
- The uvicorn trusted-proxy setup.
- Containers run as non-root with `cap_drop: ALL` and `no-new-privileges`.
- pgBackRest `aes-256-cbc` on both repos.
- sops decryption into tmpfs only.
- Workflow actions pinned by SHA with least-privilege `permissions`, no `pull_request_target`, and the same-repo checks on `workflow_run`.

## Residual risks and owner decisions

1. **Admin sees patient identity through OPD routes (owner decision).** The
   following routes allow `admin` (documented as "staff" in `platform.md`):
   - `GET /departments/{id}/queue` returns patient names and complaints;
   - `POST /patients/duplicate-check` returns names, DOB and the last 4 digits of the phone;
   - `GET /visits/{id}`, `POST /visits` and the CSV import.

   Admin can assign itself to any facility. This conflicts with "Admin has no
   access to patient clinical content" in `auth-admin.md`, and with the reason
   ABHA lookup denies admin. It was left unchanged because the platform
   contract documents it. Choose either to remove admin from these routes,
   or to state the exception in the matrix.

   **Decision (owner): allow and document.** The exception is written into
   the role matrix in `docs/api/auth-admin.md` ("Documented exception: OPD
   front-desk operations"). Queue, worklist, duplicate-check and visit reads,
   and every staff assignment including admin self-assignment, are now audited
   (`test_admin_front_desk_access_is_audited`).
2. **Hospital routes use `require_role`, not `require_action`.** These are
   `hospitals`, `visits` and `queue`. The matrix test accepts both, but these
   roles are not in POLICY or the matrix table.
3. **`script-src 'unsafe-inline'`: fixed (SR-16).**
   - `frontend/proxy.ts` sets the policy with a fresh 128-bit nonce on every
     response it handles: `script-src 'self' 'nonce-…' 'strict-dynamic'`,
     with no `'unsafe-inline'`, and `'unsafe-eval'` only under `next dev`. Next 16.5
     reads the nonce from the CSP header and puts it on its scripts (checked
     in `next/dist/server/app-render/get-script-nonce-from-header.js` and the
     bundled guide `app/guides/content-security-policy.md`).
   - Static rendering: `next build` listed every route as dynamic (ƒ) before
     and after the change, because the root layout reads cookies. No page lost
     static optimisation.
   - Where the policy lives: Next owns the page policy. Caddy's `header ?`
     default is written only when the upstream response has none (shown with
     `caddy:2.11.9-alpine`: an upstream CSP passes through unchanged, a
     response without one gets the default). The default now has no inline
     script, so a page that somehow lacks the nonce fails closed.
   - The theme comes from the cookie in server HTML (`data-theme`), with no
     inline script. The service worker registers under `worker-src 'self'`.
     A navigation it caches keeps its own CSP header and matching nonce.
   - `style-src` keeps `'unsafe-inline'`. React `style` attributes cannot
     carry a nonce, and a nonce in `style-src` would make browsers ignore
     `'unsafe-inline'`. Accepted: styles cannot run script.
   - `upgrade-insecure-requests` was dropped. All subresources are
     same-origin, Caddy sends HSTS, and the directive breaks the plain-HTTP
     local runs of the production build.
   - Proof: `tests/e2e/csp.spec.ts` (production standalone build, Chromium)
     loads sign-in, the doctor snapshot with charts and the blob-PDF viewer,
     the waiting-room display and the service worker. It fails on any
     `securitypolicyviolation` event or CSP console message. It also checks
     that three responses carry three different nonces, each matching every
     `<script>` tag. Negative controls: with `object-src 'none'` the PDF test
     failed on an `object-src` violation; with the nonce removed from the
     header every page test failed.
4. **MFA re-authentication: fixed (SR-17).** `/auth/mfa/setup` takes
   `{password}`. `/auth/mfa/disable` already took password and code. The web
   client asks for the password before it shows a secret. The client also no
   longer treats a 401 about a credential in the body (`invalid_credentials`,
   `mfa_invalid`) as an expired session: it used to refresh, retry the same
   wrong value and sign the user out (this also affected change-password and
   a wrong enrolment code).
5. **api egress: fixed (SR-18).**
   - The api and worker sit only on internal networks (`app`, `data`, `obs`,
     `proxy`). Their one way out is `egress-proxy` (Squid 7.7,
     `ubuntu/squid:7.2-26.04_stable` by digest), which is read-only, has no
     capabilities and runs unprivileged.
   - It accepts clients from `172.30.7.0/24` only, and allows `CONNECT` to
     port 443 only for `deploy/egress-proxy/allowlist.txt`:
     `asia-south1-aiplatform.googleapis.com`, `oauth2.googleapis.com`,
     `api.sarvam.ai` and the S3 host. There is no TLS interception.
   - Caddy and web reach the api over the internal `app` network; web lost
     internet access too, which it never needed.
   - Checked: `docker compose config`. A local stack with the same networks
     (stock Caddy publishing a port, a stand-in api, the proxy) showed:
     - the api had no direct route;
     - an allowed host was tunnelled (`TCP_TUNNEL/200`), another got
       `TCP_DENIED/403`;
     - the api saw Caddy as `172.30.6.10`.
   - Libraries checked with installed versions against the proxy: httpx
     0.29, the LiteLLM 1.114 `HTTPHandler`, google-auth 2.63 through
     requests 2.34, and botocore 1.45 each sent `CONNECT` through
     `HTTPS_PROXY`; `aiplatform.googleapis.com` (global) and
     `example.com` were refused.
   - The LiteLLM cost-map fetch (`raw.githubusercontent.com`) is already
     off (`LITELLM_LOCAL_MODEL_COST_MAP`), and the proxy would refuse it.
   - Residual: clamav (freshclam), postgres (pgBackRest repo2), openobserve
     (S3) and glitchtip (SMTP) still use the `egress` network directly. None
     handles requests from the internet.
   - **Owner action:** if object storage is not AWS `ap-south-1`, put the
     provider's S3 host in the allow-list before the first deploy. Otherwise
     uploads, file views and `/health/ready` fail closed.
6. **`encounter_id` on upload: fixed (SR-15).** The impact was confirmed (see
   the table). The check was not in place before; the test failed on the
   unfixed code.
7. **Offline cache key.** The key is non-extractable but stored in IndexedDB
   in the same profile, as documented in `lib/offline/crypto.ts`. Shared
   terminals need full-disk encryption and OS accounts per user.
8. **Prompt injection** cannot be fully closed in the prompt. The human
   verification gate is the control that matters. Keep it mandatory.

## Recommended next steps

- Decide item 1 and update `docs/api/auth-admin.md` and `platform.md` to match.
- Move the hospital, visit and queue routes onto named `require_action` actions.
- Run an authenticated DAST pass (for example OWASP ZAP) against a staging
  stack behind the real Caddy. Include a browser check of SR-07, and of the CSP in Firefox and Safari
  (only Chromium was tested).
- Fuzz the PDF path with hostile files (deep object trees, huge images,
  JBIG2 and JPX streams) in a memory-limited worker.
