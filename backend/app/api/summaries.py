"""Summary routes: generate and fetch a patient's citation-backed snapshot.

Generation runs as a durable job on the ``llm`` queue (app.workers.tasks) so
the request returns fast (PROJECT.md section 6b). The doctor UI polls GET until
a summary exists; ``is_stale`` says when the record has changed since.
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api._consent import consent_gate
from app.core import ratelimit
from app.core.security import get_current_user, require_action
from app.db.models import AuditAction, ConsentScope, Patient, Summary
from app.db.session import get_db, get_sessionmaker
from app.governance import audited
from app.rag.summary import build_summary_read
from app.workers.tasks import enqueue_summary
from app.schemas.summary import SummaryGenerateResponse, SummaryRead

from app.core.scoping import require_patient_access  # platform: facility scope

router = APIRouter(prefix="/patients", tags=["summaries"])


@router.post(
    "/{patient_id}/summary",
    response_model=SummaryGenerateResponse,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[
        require_action("summary.generate"),
        Depends(require_patient_access()),  # facility scope
        # LLM-backed: bounded per user.
        ratelimit.rate_limit("llm", "rate_limit_llm", per="user"),
        audited(AuditAction.generate_summary, resource_type="summary"),
    ],
)
def create_summary(
    patient_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
) -> SummaryGenerateResponse:
    patient = db.get(Patient, patient_id)
    if patient is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Patient not found"
        )
    # Durable job on the ``llm`` queue; repeat clicks collapse into one job.
    enqueue_summary(db, patient_id, patient.preferred_language)
    db.commit()
    return SummaryGenerateResponse(status="generating")


@router.get(
    "/{patient_id}/summary",
    response_model=SummaryRead,
    dependencies=[
        require_action("summary.read"),
        Depends(require_patient_access()),  # facility scope
        Depends(consent_gate(AuditAction.view_summary, scope=ConsentScope.summary_only)),
        audited(AuditAction.view_summary, resource_type="summary"),
    ],
)
def get_summary(
    patient_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
) -> SummaryRead:
    stmt = (
        select(Summary)
        .where(Summary.patient_id == patient_id)
        .order_by(Summary.created_at.desc())
        .limit(1)
    )
    summary = db.execute(stmt).scalars().first()
    if summary is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="No summary yet"
        )
    return build_summary_read(summary, db)
