"""Patient routes: create, list, get.

Reception and doctors register and read patients (docs/api/auth-admin.md).
Every read is audited with its outcome; creation is audited in the same
transaction as the insert.
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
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
    db: Annotated[Session, Depends(get_db)],
    scope: Annotated[PatientScope, Depends(get_patient_scope)],
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[Patient]:
    stmt = (
        select(Patient)
        .order_by(Patient.created_at.desc(), Patient.id)
        .limit(min(limit, 200))
        .offset(offset)
    )
    stmt = apply_patient_scope(stmt, scope)  # platform
    return list(db.execute(stmt).scalars().all())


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
