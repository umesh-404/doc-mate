"""Patient-access scoping by facility assignment.

A user may read a patient only when the patient belongs to a facility the user
holds an active :class:`~app.db.models.StaffAssignment` at. There is no global
"see everyone" role: a platform admin manages facilities and staff, and gets
patient access the same way as everyone else, by being assigned.

Two building blocks:

``get_patient_scope``
    FastAPI dependency returning a :class:`PatientScope` (the user plus the set
    of facility ids they may read). Use it on list routes together with
    :func:`apply_patient_scope` to filter a ``select(Patient)``.

``require_patient_access(...)``
    Dependency factory for patient-scoped detail routes. It resolves the
    patient from a path/query parameter (or from a document id) and answers
    **404** when the patient is outside the user's scope, so the response does
    not reveal that the record exists. Put it first in a route's
    ``dependencies=[...]`` so consent and audit run only for in-scope reads.

Patients whose ``facility_id`` is NULL are reachable by nobody. Migration 0005
attaches every pre-existing patient (and user) to a default facility.

Restricted records (an erasure request was fulfilled, see
``app/governance/erasure.py``) are kept only for mandatory medical-record
retention. Every helper here answers 404 for them, exactly as for a patient
outside the user's facilities, and :func:`assert_patient_access` (the
``require_action`` hook) does the same for every action except the
data-rights actions in :data:`RESTRICTED_RECORD_ACTIONS`.

"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy import Select, false, select
from sqlalchemy.orm import Session

from app.core.security import get_current_user
from app.db.models import Document, Patient, StaffAssignment, User
from app.db.session import get_db


@dataclass(frozen=True)
class PatientScope:
    """What the current user may read."""

    user: User
    facility_ids: frozenset[uuid.UUID] = field(default_factory=frozenset)
    department_ids: frozenset[uuid.UUID] = field(default_factory=frozenset)

    def allows_facility(self, facility_id: uuid.UUID | None) -> bool:
        return facility_id is not None and facility_id in self.facility_ids


def _as_uuid(value: Any) -> uuid.UUID | None:
    if isinstance(value, uuid.UUID):
        return value
    try:
        return uuid.UUID(str(value))
    except (TypeError, ValueError):
        return None


def load_scope(db: Session, user: User) -> PatientScope:
    """Build the scope for ``user`` from their active staff assignments."""
    rows = db.execute(
        select(StaffAssignment.facility_id, StaffAssignment.department_id).where(
            StaffAssignment.user_id == user.id,
            StaffAssignment.is_active.is_(True),
        )
    ).all()
    return PatientScope(
        user=user,
        facility_ids=frozenset(r[0] for r in rows),
        department_ids=frozenset(r[1] for r in rows if r[1] is not None),
    )


def get_patient_scope(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> PatientScope:
    """FastAPI dependency: the current user's patient-access scope."""
    return load_scope(db, user)


def apply_patient_scope(stmt: Select, scope: PatientScope, model: Any = Patient) -> Select:
    """Restrict a select over ``model`` (Patient or anything with facility_id)."""
    if not scope.facility_ids:
        return stmt.where(false())
    stmt = stmt.where(model.facility_id.in_(scope.facility_ids))
    if model is Patient:
        stmt = stmt.where(Patient.restricted_at.is_(None))
    return stmt


def _not_found(what: str = "Patient") -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail={"code": f"{what.lower()}_not_found", "message": f"{what} not found"},
    )


#: Actions that may still address a restricted (erased) record.
RESTRICTED_RECORD_ACTIONS: frozenset[str] = frozenset(
    {"data_request.create", "data_request.list", "data_request.read", "data_request.export"}
)


def is_restricted(patient: Patient | None) -> bool:
    return patient is not None and patient.restricted_at is not None


def check_patient_access(
    db: Session, scope: PatientScope, patient_id: uuid.UUID
) -> Patient:
    """Return the patient if in scope, else raise 404."""
    patient = db.get(Patient, patient_id)
    if patient is None or not scope.allows_facility(patient.facility_id) or is_restricted(patient):
        raise _not_found()
    return patient


def assert_patient_access(db: Session, user: User, patient_id: uuid.UUID, *, action: str) -> None:
    """``require_action`` hook (app.core.authz.check_patient_scope).

    Facility scope is enforced by :func:`require_patient_access` on each
    route; this hook adds the erasure restriction, so no clinical route can
    serve a restricted record even if it forgets the scoping dependency.
    """
    if action in RESTRICTED_RECORD_ACTIONS:
        return
    if is_restricted(db.get(Patient, patient_id)):
        raise _not_found()


def _check_existing(
    db: Session, scope: PatientScope, patient_id: uuid.UUID, *, allow_restricted: bool = False
) -> Patient | None:
    """Like :func:`check_patient_access` but lets a missing patient through.

    The route then answers its own 404, inside the audit wrapper, so a probe
    for a non-existent id is still recorded. A patient that exists outside the
    user's facilities gets the same 404 here, before consent or audit run.
    """
    patient = db.get(Patient, patient_id)
    if patient is None:
        return None
    if not scope.allows_facility(patient.facility_id):
        raise _not_found()
    if is_restricted(patient) and not allow_restricted:
        raise _not_found()
    return patient


def require_patient_access(
    patient_param: str = "patient_id",
    *,
    document_param: str | None = None,
    via_model: Any = None,
    via_param: str | None = None,
    allow_restricted: bool = False,
):
    """Dependency factory: 404 unless the addressed patient is in scope.

    ``patient_param`` is read from the path, then the query string. With
    ``document_param`` the patient is resolved through the document instead
    (an unknown document is left to the route to 404). ``via_model`` +
    ``via_param`` generalise this to any row with a ``patient_id`` column,
    e.g. ``via_model=ConsultNote, via_param="note_id"``. ``allow_restricted``
    is for the data-rights routes only: a principal whose record is
    restricted may still file a request about it.
    """
    if document_param is not None:
        via_model, via_param = Document, document_param

    def _dependency(
        request: Request,
        scope: PatientScope = Depends(get_patient_scope),
        db: Session = Depends(get_db),
    ) -> Patient | None:
        if via_model is not None and via_param is not None:
            raw = request.path_params.get(via_param) or request.query_params.get(via_param)
            row_id = _as_uuid(raw)
            row = db.get(via_model, row_id) if row_id else None
            if row is None:
                return None
            patient = db.get(Patient, row.patient_id)
            if patient is None or not scope.allows_facility(patient.facility_id) or is_restricted(patient):
                raise _not_found("Document" if via_model is Document else "Record")
            return patient

        raw = request.path_params.get(patient_param) or request.query_params.get(
            patient_param
        )
        patient_id = _as_uuid(raw)
        if patient_id is None:
            # Let FastAPI's own validation report a malformed id.
            return None
        return _check_existing(db, scope, patient_id, allow_restricted=allow_restricted)

    return _dependency


def user_facility_ids(db: Session, user: User) -> frozenset[uuid.UUID]:
    """Convenience wrapper used outside request handling (workers, CLI)."""
    return load_scope(db, user).facility_ids
