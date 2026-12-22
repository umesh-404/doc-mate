"""OPD triage + queue-intelligence routes.

Serves a *suggested* review priority for the waiting list, computed offline and
deterministically from records already ingested (:mod:`app.triage`). Nothing
here is a diagnosis and nothing here decides who is seen: the response carries
both the arrival order and the suggested order so a triage nurse or doctor can
see the difference and override it (PROJECT.md section 4).

Nothing is persisted — the score is recomputed per request, so a suggestion can
never go stale or harden into a stored clinical assertion.
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.core.security import require_action
from app.db.models import AuditAction, Patient
from app.db.session import get_db
from app.governance import audited
from app.schemas.triage import QueueRead, TriageRead
from app.triage.queue import build_queue, triage_patient
from app.triage.scoring import TRIAGE_DISCLAIMER

from app.core.scoping import (  # platform: facility scope
    PatientScope,
    get_patient_scope,
    require_patient_access,
)
from app.opd.queue import todays_active_visits  # platform

router = APIRouter(tags=["triage"])


@router.get(
    "/triage/queue",
    response_model=QueueRead,
    dependencies=[
        require_action("triage.queue"),
        audited(AuditAction.view_triage, resource_type="triage_queue"),
    ],
)
def get_triage_queue(
    db: Annotated[Session, Depends(get_db)],
    scope: Annotated[PatientScope, Depends(get_patient_scope)],  # platform
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    department_id: uuid.UUID | None = None,  # platform
) -> QueueRead:
    """Return today's waiting list in arrival order and in suggested review order.

    Scoped to today's active OPD visits: one department when ``department_id``
    is given, otherwise every department of the caller's facilities.
    """
    visits = todays_active_visits(db, scope, department_id)  # platform
    queue = build_queue(db, visits, limit=limit)
    queue["disclaimer"] = TRIAGE_DISCLAIMER
    return QueueRead(**queue)


@router.get(
    "/patients/{patient_id}/triage",
    response_model=TriageRead,
    dependencies=[
        require_action("triage.patient"),
        Depends(require_patient_access()),  # facility scope
        audited(AuditAction.view_triage, resource_type="triage"),
    ],
)
def get_patient_triage(
    patient_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
) -> TriageRead:
    """Return one patient's suggested review priority and its cited reasons."""
    patient = db.get(Patient, patient_id)
    if patient is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Patient not found"
        )
    score, _meta = triage_patient(db, patient)
    return TriageRead(patient_id=patient.id, **score.to_dict())
