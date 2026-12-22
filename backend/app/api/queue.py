"""Queue routes: the department OPD queue, the counter display, document
processing status (job queue + dead letters) and clinical-item review.
"""

from __future__ import annotations

import uuid
from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.scoping import PatientScope, check_patient_access, get_patient_scope
from app.core.security import require_action
from app.db.models import (
    AuditAction,
    ClinicalItem,
    Document,
    DocumentStatus,
    Patient,
)
from app.db.session import get_db
from app.governance.audit import audited, record_access
from app.opd.errors import api_error
from app.opd.queue import department_in_scope, display_board, list_department_queue
from app.opd.review import edit_item, reject_item, reset_item
from app.schemas.document import ClinicalItemRead
from app.schemas.visit import (
    DisplayBoard,
    ItemEdit,
    ItemReject,
    ProcessingList,
    ProcessingStatus,
    QueueItem,
    QueuePageRead,
    VisitStatusLiteral,
)
from app.triage.scoring import TRIAGE_DISCLAIMER
from app.workers.tasks import enqueue_ingestion

router = APIRouter(tags=["queue"])

# Item review changes clinical content: the same roles as document.verify.
# Admin is not a clinical role (docs/api/auth-admin.md).


# ---------------------------------------------------------------------------
# Department queue
# ---------------------------------------------------------------------------
@router.get(
    "/departments/{department_id}/queue",
    response_model=QueuePageRead,
    dependencies=[
        require_action("queue.read"),
        # Rows carry patient names; admin can reach this route (front-desk
        # exception), so every read is audited.
        audited(AuditAction.list_patients, resource_type="queue", resource_param="department_id"),
    ],
)
def department_queue(
    department_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    scope: Annotated[PatientScope, Depends(get_patient_scope)],
    day: Annotated[date | None, Query(alias="date")] = None,
    status_filter: Annotated[list[VisitStatusLiteral] | None, Query(alias="status")] = None,
    order: Literal["token", "suggested"] = "token",
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> QueuePageRead:
    """The department's visits for a day (default: today, facility time).

    ``order=token`` is the real queue (stable: token number, then id).
    ``order=suggested`` lists in-consult first, then waiting visits with staff
    priority overrides first and the triage suggestion after; it is a view
    and changes nothing.
    """
    dept = department_in_scope(db, scope, department_id)
    page = list_department_queue(
        db, dept, day=day, statuses=status_filter, order=order, limit=limit, offset=offset
    )
    return QueuePageRead(
        department_id=dept.id,
        date=page.day,
        order=order,
        total=page.total,
        limit=limit,
        offset=offset,
        items=[QueueItem(**it) for it in page.items],
        disclaimer=TRIAGE_DISCLAIMER if order == "suggested" else None,
    )


@router.get(
    "/departments/{department_id}/queue/display",
    response_model=DisplayBoard,
    dependencies=[require_action("queue.read")],
)
def department_display(
    department_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    scope: Annotated[PatientScope, Depends(get_patient_scope)],
) -> dict:
    """Waiting-room display: token labels only (no names, no triage)."""
    return display_board(db, department_in_scope(db, scope, department_id))


# ---------------------------------------------------------------------------
# Document processing (job queue visibility, dead letters, re-process)
# ---------------------------------------------------------------------------
def _processing(doc: Document) -> ProcessingStatus:
    return ProcessingStatus(
        document_id=doc.id,
        patient_id=doc.patient_id,
        status=doc.status.value,
        attempts=doc.processing_attempts or 0,
        last_job_id=doc.last_job_id,
        error=doc.error_reason,
        processing_started_at=doc.processing_started_at,
        processed_at=doc.processed_at,
        updated_at=doc.updated_at,
    )


def _document_in_scope(db: Session, scope: PatientScope, document_id: uuid.UUID) -> Document:
    doc = db.get(Document, document_id)
    if doc is None:
        raise api_error(404, "document_not_found", "Document not found")
    patient = db.get(Patient, doc.patient_id)
    if patient is None or not scope.allows_facility(patient.facility_id):
        raise api_error(404, "document_not_found", "Document not found")
    return doc


@router.get(
    "/documents/{document_id}/processing",
    response_model=ProcessingStatus,
    dependencies=[require_action("document.processing")],
)
def document_processing(
    document_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    scope: Annotated[PatientScope, Depends(get_patient_scope)],
) -> ProcessingStatus:
    return _processing(_document_in_scope(db, scope, document_id))


@router.get(
    "/jobs/documents",
    response_model=ProcessingList,
    dependencies=[require_action("jobs.read")],
)
def list_document_jobs(
    db: Annotated[Session, Depends(get_db)],
    scope: Annotated[PatientScope, Depends(get_patient_scope)],
    status_filter: Annotated[
        Literal["uploaded", "processing", "extracted", "verified", "failed"], Query(alias="status")
    ] = "failed",
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> ProcessingList:
    """Documents by processing state in the caller's facilities. The default,
    ``failed``, is the dead-letter list: every retry was used up, or the file
    could not be processed at all."""
    if not scope.facility_ids:
        return ProcessingList(total=0, items=[])
    where = [
        Document.status == DocumentStatus(status_filter),
        Patient.facility_id.in_(scope.facility_ids),
    ]
    base = select(Document).join(Patient, Patient.id == Document.patient_id).where(*where)
    total = int(
        db.execute(
            select(func.count()).select_from(Document).join(Patient, Patient.id == Document.patient_id).where(*where)
        ).scalar_one()
    )
    rows = db.execute(
        base.order_by(Document.updated_at.desc(), Document.id).limit(limit).offset(offset)
    ).scalars()
    return ProcessingList(total=total, items=[_processing(d) for d in rows])


@router.post(
    "/documents/{document_id}/reprocess",
    response_model=ProcessingStatus,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[require_action("document.reprocess")],
)
def reprocess_document(
    document_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    scope: Annotated[PatientScope, Depends(get_patient_scope)],
    force: bool = False,
) -> ProcessingStatus:
    """Re-run extraction for a document (typically a failed one).

    Already-reviewed items are kept (re-ingestion is idempotent by natural
    key). A document still being processed is refused unless ``force``; a
    verified document needs ``force`` because it returns to review.
    """
    doc = _document_in_scope(db, scope, document_id)
    if doc.status == DocumentStatus.processing and not force:
        raise api_error(409, "already_processing", "This document is being processed")
    if doc.status == DocumentStatus.verified and not force:
        raise api_error(409, "already_verified", "Pass force=true to re-open a verified document")
    doc.status = DocumentStatus.uploaded
    doc.error_reason = None
    doc.processing_attempts = 0
    enqueue_ingestion(db, doc.id)
    db.commit()
    db.refresh(doc)
    return _processing(doc)


# ---------------------------------------------------------------------------
# Clinical-item review: edit, reject (with reason), reset
# ---------------------------------------------------------------------------
def _item_in_scope(db: Session, scope: PatientScope, item_id: uuid.UUID) -> ClinicalItem:
    item = db.get(ClinicalItem, item_id)
    if item is None:
        raise api_error(404, "item_not_found", "Item not found")
    check_patient_access(db, scope, item.patient_id)
    return item


def _audit_item(db: Session, scope: PatientScope, item: ClinicalItem, kind: str) -> None:
    """Audit row for an item review, committed with the change itself."""
    record_access(
        db,
        actor=scope.user,
        action=AuditAction.verify_items,
        resource_type="clinical_item",
        resource_id=item.id,
        patient_id=item.patient_id,
        details={"kind": kind},
    )


@router.patch(
    "/clinical-items/{item_id}",
    response_model=ClinicalItemRead,
    dependencies=[require_action("clinical_item.review")],
)
def edit_clinical_item(
    item_id: uuid.UUID,
    payload: ItemEdit,
    db: Annotated[Session, Depends(get_db)],
    scope: Annotated[PatientScope, Depends(get_patient_scope)],
) -> ClinicalItemRead:
    """Correct an extracted item. The original values are kept; the item
    counts as verified by the editor."""
    item = _item_in_scope(db, scope, item_id)
    changes = payload.model_dump(exclude_unset=True, exclude={"reason"})
    if not changes:
        raise api_error(422, "nothing_to_change", "Send at least one field to change")
    edit_item(item, scope.user, changes, payload.reason)
    _audit_item(db, scope, item, "item_edit")
    db.commit()
    db.refresh(item)
    return ClinicalItemRead.from_orm_item(item)


@router.post(
    "/clinical-items/{item_id}/reject",
    response_model=ClinicalItemRead,
    dependencies=[require_action("clinical_item.review")],
)
def reject_clinical_item(
    item_id: uuid.UUID,
    payload: ItemReject,
    db: Annotated[Session, Depends(get_db)],
    scope: Annotated[PatientScope, Depends(get_patient_scope)],
) -> ClinicalItemRead:
    """Mark an extraction as wrong. It is excluded from summaries and alerts."""
    item = _item_in_scope(db, scope, item_id)
    reject_item(item, scope.user, payload.reason)
    _audit_item(db, scope, item, "item_reject")
    db.commit()
    db.refresh(item)
    return ClinicalItemRead.from_orm_item(item)


@router.post(
    "/clinical-items/{item_id}/reset",
    response_model=ClinicalItemRead,
    dependencies=[require_action("clinical_item.review")],
)
def reset_clinical_item(
    item_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    scope: Annotated[PatientScope, Depends(get_patient_scope)],
) -> ClinicalItemRead:
    """Return an item to pending review (undo an accept or a reject)."""
    item = _item_in_scope(db, scope, item_id)
    reset_item(item)
    _audit_item(db, scope, item, "item_reset")
    db.commit()
    db.refresh(item)
    return ClinicalItemRead.from_orm_item(item)
