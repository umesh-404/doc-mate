"""Patient routes: create, list, get.

Reception and doctors register and read patients (docs/api/auth-admin.md).
Every read is audited with its outcome; creation is audited in the same
transaction as the insert.
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.api._consent import consent_gate

# --- platform: facility scoping (app.core.scoping) -------------------------
from app.core.scoping import (
    PatientScope,
    apply_patient_scope,
    get_patient_scope,
    require_patient_access,
)
from app.core.security import CurrentUser, require_action
from app.db.models import AuditAction, Patient
from app.db.session import get_db
from app.governance import audited, record_access
from app.opd.patients import assign_new_patient_identity
from app.schemas.patient import PatientCreate, PatientRead

# ---------------------------------------------------------------------------

router = APIRouter(prefix="/patients", tags=["patients"])


@router.post(
    "",
    response_model=PatientRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=[require_action("patient.create")],
)
def create_patient(
    payload: PatientCreate,
    db: Annotated[Session, Depends(get_db)],
    user: CurrentUser,
    scope: Annotated[PatientScope, Depends(get_patient_scope)],
) -> Patient:
    patient = Patient(**payload.model_dump(exclude={"facility_id"}))
    assign_new_patient_identity(db, scope, patient, payload.facility_id)  # platform
    db.add(patient)
    db.flush()
    record_access(
        db,
        actor=user,
        action=AuditAction.create_patient,
        resource_type="patient",
        resource_id=patient.id,
        patient_id=patient.id,
        outcome=201,
    )
    db.commit()
    db.refresh(patient)
    return patient


@router.get(
    "",
    response_model=list[PatientRead],
    dependencies=[
        require_action("patient.list"),
        audited(AuditAction.list_patients, resource_type="patient_list"),
    ],
)
def list_patients(
    response: Response,
    db: Annotated[Session, Depends(get_db)],
    scope: Annotated[PatientScope, Depends(get_patient_scope)],
    q: Annotated[str | None, Query(max_length=128)] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[Patient]:
    """Patients of the caller's facilities, newest first.

    ``q`` matches the name as a case-insensitive substring, or the UHID, phone
    number or ABHA id exactly. ``X-Total-Count`` carries the number of matches
    before ``limit``/``offset``.
    """
    stmt = apply_patient_scope(select(Patient), scope)  # platform
    term = (q or "").strip()
    if term:
        stmt = stmt.where(patient_search_clause(term))
    total = db.execute(
        select(func.count()).select_from(stmt.order_by(None).subquery())
    ).scalar_one()
    response.headers["X-Total-Count"] = str(int(total))
    page = (
        stmt.order_by(Patient.created_at.desc(), Patient.id)
        .limit(min(limit, 200))
        .offset(offset)
    )
    return list(db.execute(page).scalars().all())


def _like_escape(term: str) -> str:
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def patient_search_clause(term: str):
    """Name substring (case-insensitive, LIKE wildcards escaped) or an exact
    UHID / phone / ABHA id."""
    return or_(
        Patient.full_name.ilike(f"%{_like_escape(term)}%", escape="\\"),
        Patient.uhid == term,
        Patient.phone == term,
        Patient.abha_id == term,
    )


@router.get(
    "/{patient_id}",
    response_model=PatientRead,
    dependencies=[
        require_action("patient.read"),
        Depends(require_patient_access()),  # facility scope
        # Consent is evaluated before the access is logged, so a denial is
        # recorded as a denial rather than as a successful view.
        Depends(consent_gate(AuditAction.view_patient)),
        audited(
            AuditAction.view_patient,
            resource_type="patient",
            resource_param="patient_id",
        ),
    ],
)
def get_patient(
    patient_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
) -> Patient:
    patient = db.get(Patient, patient_id)
    if patient is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Patient not found"
        )
    return patient
