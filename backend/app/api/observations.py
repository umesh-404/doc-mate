"""Observation series for charts: ``GET /patients/{patient_id}/observations``.

Reads ``ClinicalItem`` rows of kind ``observation`` (lab values, vitals) with
the optional keys the extraction layer writes into ``ClinicalItem.data``
(``value_num``, ``reference_range``, ``flag``, ``citation``). Every key is
optional and wrong shapes are dropped, never raised. Rejected items are never
returned; unverified items are, with ``verified=false``, so the UI can mark
them.
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api._consent import consent_gate
from app.core.scoping import require_patient_access
from app.core.security import require_action
from app.db.models import (
    AuditAction,
    ClinicalItem,
    ClinicalItemKind,
    ConsentScope,
    Patient,
    ReviewStatus,
)
from app.db.session import get_db
from app.governance import audited
from app.schemas.clinical import (
    ObservationRead,
    parse_citation,
    parse_flag,
    parse_number,
    parse_reference_range,
)

router = APIRouter(prefix="/patients", tags=["clinical"])


def observation_read(item: ClinicalItem) -> ObservationRead:
    data = item.data if isinstance(item.data, dict) else {}
    return ObservationRead(
        id=item.id,
        label=item.label,
        value=item.value,
        value_num=parse_number(data.get("value_num")),
        unit=item.unit,
        effective_date=item.effective_date,
        reference_range=parse_reference_range(data.get("reference_range")),
        flag=parse_flag(data.get("flag")),
        verified=bool(item.verified),
        review_status=str(item.review_status or ReviewStatus.pending.value),
        confidence=item.confidence,
        source_document_id=item.source_document_id,
        citation=parse_citation(data.get("citation")),
    )


@router.get(
    "/{patient_id}/observations",
    response_model=list[ObservationRead],
    dependencies=[
        require_action("clinical.observations"),
        Depends(require_patient_access()),  # facility scope
        Depends(
            consent_gate(AuditAction.view_clinical_data, scope=ConsentScope.full_record)
        ),
        audited(AuditAction.view_clinical_data, resource_type="observations"),
    ],
)
def list_observations(
    patient_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    label: Annotated[str | None, Query(max_length=512)] = None,
    limit: Annotated[int, Query(ge=1, le=1000)] = 200,
) -> list[ObservationRead]:
    """Observations sorted by label, then effective date (oldest first, undated
    last). ``label`` filters by a case-insensitive exact match."""
    if db.get(Patient, patient_id) is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "patient_not_found", "message": "Patient not found"},
        )
    stmt = select(ClinicalItem).where(
        ClinicalItem.patient_id == patient_id,
        ClinicalItem.kind == ClinicalItemKind.observation,
        ClinicalItem.review_status != ReviewStatus.rejected.value,
    )
    if label and label.strip():
        stmt = stmt.where(func.lower(ClinicalItem.label) == label.strip().lower())
    stmt = stmt.order_by(
        func.lower(ClinicalItem.label),
        ClinicalItem.effective_date.asc().nulls_last(),
        ClinicalItem.created_at.asc(),
        ClinicalItem.id,
    ).limit(limit)
    return [observation_read(it) for it in db.execute(stmt).scalars()]
