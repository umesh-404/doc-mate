"""Role x action authorization matrix (single source of truth).

Every route in ``app/api`` declares the action it performs with
``require_action("<action>")``; this table says which roles may perform it.
``docs/api/auth-admin.md`` documents the reasoning, and
``tests/test_authz_matrix.py`` checks every registered route against it.

Principles
    * Least privilege: reception registers patients, handles documents and
      the queue; doctors see clinical content; admins manage accounts and
      review the audit trail but are **not** clinical users and see no
      patient content.
    * Consent is a clinical attestation recorded by the treating doctor.
      Reception can see whether consent exists (to prompt for it), not record
      or revoke it.
    * Consult notes (transcripts) and the FHIR export are doctor-only.

Patient scoping
    Facility / care-team scoping is implemented in ``app/core/scoping.py``
    (backend-platform). :func:`check_patient_scope` is the single hook every
    authorized route passes through; it delegates to that module when present.
"""

from __future__ import annotations

import importlib
import uuid
from typing import Any

R = "reception"
D = "doctor"
A = "admin"

#: action -> roles allowed. Keep in sync with docs/api/auth-admin.md.
POLICY: dict[str, frozenset[str]] = {
    # Patients
    "patient.create": frozenset({R, D}),
    "patient.list": frozenset({R, D}),
    "patient.read": frozenset({R, D}),
    "patient.search_record": frozenset({D}),
    # Documents
    "document.upload": frozenset({R, D}),
    "document.list": frozenset({R, D}),
    "document.read": frozenset({R, D}),
    "document.verify": frozenset({R, D}),
    # Summaries and derived clinical views
    "summary.generate": frozenset({D}),
    "summary.read": frozenset({D}),
    "summary.translate": frozenset({D}),
    "summary.evaluate": frozenset({D}),
    "evaluation.benchmark": frozenset({D}),
    "clinical.interactions": frozenset({D}),
    "clinical.codes": frozenset({D}),
    "clinical.observations": frozenset({R, D}),
    "summary.feedback": frozenset({D}),
    "feedback.read": frozenset({A}),
    "coding.search": frozenset({R, D}),
    # Interoperability
    "fhir.export": frozenset({D}),
    "abha.lookup": frozenset({R, D}),
    # Governance
    "consent.read": frozenset({R, D}),
    "consent.grant": frozenset({D}),
    # Withdrawal as easy as giving (DPDP s.6(4)): the desk may take it too.
    "consent.revoke": frozenset({R, D}),
    "consent.notice": frozenset({R, D, A}),
    "audit.patient": frozenset({D, A}),
    "audit.recent": frozenset({A}),
    "audit.verify": frozenset({A}),
    # Data-principal rights, retention and breach (DPDP Act ss.11-14)
    "data_request.create": frozenset({R, A}),
    "data_request.list": frozenset({R, A}),
    "data_request.read": frozenset({R, A}),
    "data_request.export": frozenset({R, A}),
    "data_request.process": frozenset({A}),
    "retention.read": frozenset({A}),
    "retention.run": frozenset({A}),
    "incident.read": frozenset({A}),
    "incident.manage": frozenset({A}),
    # OPD
    "triage.queue": frozenset({R, D}),
    "triage.patient": frozenset({R, D}),
    "consult.capture": frozenset({D}),
    "consult.read": frozenset({D}),
    "consult.verify": frozenset({D}),
    "voice.transcribe": frozenset({R, D}),
    "surveillance.read": frozenset({D, A}),
    # Hospitals (handlers narrow non-admins to their own facilities/assignments)
    "facility.read": frozenset({R, D, A}),
    "staff.read": frozenset({R, D, A}),
    "display.manage": frozenset({A}),
    # OPD platform. Admin keeps front-desk access by the owner's decision
    # (docs/api/auth-admin.md, "Documented exception"); never clinical content.
    "queue.read": frozenset({R, D, A}),
    "visit.create": frozenset({R, A}),
    "visit.read": frozenset({R, D, A}),
    "visit.update": frozenset({R, D, A}),
    "visit.import": frozenset({R, A}),
    "visit.worklist": frozenset({D, A}),
    "patient.duplicate_check": frozenset({R, A}),
    "document.processing": frozenset({R, D, A}),
    "document.reprocess": frozenset({R, A}),
    "jobs.read": frozenset({R, A}),
    "clinical_item.review": frozenset({R, D}),
    "facility.manage": frozenset({A}),
    "staff.manage": frozenset({A}),
    # Accounts
    "users.list": frozenset({A}),
    "admin.users": frozenset({A}),
}

#: Routes that need no authentication at all.
PUBLIC_PATHS: frozenset[str] = frozenset(
    {
        "/",
        "/health",
        "/health/live",
        "/health/ready",
        "/auth/login",
        "/auth/refresh",
        "/auth/logout",
        "/docs",
        "/docs/oauth2-redirect",
        "/redoc",
        "/openapi.json",
        # Waiting-room screens: the display token in the path is the credential.
        "/display/{token}",
    }
)

#: Routes any signed-in user may call (their own account).
SELF_SERVICE_PATHS: frozenset[str] = frozenset(
    {
        "/auth/me",
        "/auth/change-password",
        "/auth/mfa/setup",
        "/auth/mfa/verify",
        "/auth/mfa/disable",
    }
)


def roles_for(action: str) -> frozenset[str]:
    try:
        return POLICY[action]
    except KeyError as exc:  # a typo must fail at import, not open a route
        raise KeyError(f"unknown authorization action: {action}") from exc


def _scoping_module():
    try:
        return importlib.import_module("app.core.scoping")
    except ModuleNotFoundError:
        return None


def check_patient_scope(db: Any, user: Any, path_params: dict[str, Any], action: str) -> None:
    """Hook: may ``user`` touch the patient this request is about?

    Called for every route guarded by ``require_action``. Without
    ``app.core.scoping`` (or without its ``assert_patient_access``) every
    patient is in scope, which is today's single-facility behaviour. The
    scoping module should raise ``HTTPException(403|404)`` to refuse.
    """
    module = _scoping_module()
    hook = getattr(module, "assert_patient_access", None) if module else None
    if hook is None:
        return
    patient_id = path_params.get("patient_id")
    if patient_id is None:
        return
    try:
        pid = uuid.UUID(str(patient_id))
    except ValueError:
        return
    hook(db, user, pid, action=action)


def matrix_rows() -> list[tuple[str, dict[str, bool]]]:
    """``[(action, {role: allowed})]`` for docs and tests."""
    roles = (R, D, A)
    return [(action, {r: r in allowed for r in roles}) for action, allowed in POLICY.items()]
