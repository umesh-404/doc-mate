"""Data-principal request routes (DPDP Act 2023 ss.11-14).

Reception logs a request on the patient's behalf after checking identity;
the admin acting as grievance officer / DPO reviews and decides it. The
export for a fulfilled access request may be printed by either, at the desk
or by the grievance officer, and every export is audited (``data_export``).

All routes are facility-scoped: a request is visible only to staff assigned
to the facility that holds the record. Patient-addressed routes accept
restricted (erased) records, so a principal can still raise a grievance.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, status
from fastapi.responses import HTMLResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.scoping import PatientScope, get_patient_scope, require_patient_access
from app.core.security import get_current_user, require_action
from app.db.compliance_models import DataRequest
from app.db.models import AuditAction, Patient, User
from app.db.session import get_db
from app.governance import data_rights as svc
from app.governance.audit import audited
from app.opd.errors import api_error
from app.schemas.compliance import (
    DataRequestCreate,
    DataRequestDetail,
    DataRequestEventRead,
    DataRequestList,
    DataRequestNote,
    DataRequestRead,
    DataRequestTransition,
    TransitionResult,
)

router = APIRouter(tags=["data-rights"])

Db = Annotated[Session, Depends(get_db)]
Scope = Annotated[PatientScope, Depends(get_patient_scope)]


def _read(db: Session, req: DataRequest) -> DataRequestRead:
    patient = db.get(Patient, req.patient_id) if req.patient_id else None
    out = DataRequestRead.model_validate(req)
    out.overdue = svc.is_overdue(req)
    if patient is not None:
        out.patient_name = patient.full_name
        out.patient_uhid = patient.uhid
        out.patient_restricted = patient.restricted_at is not None
        out.retention_until = patient.retention_until
    return out


def _request_in_scope(db: Session, scope: PatientScope, request: Request, request_id: uuid.UUID) -> DataRequest:
    req = db.get(DataRequest, request_id)
    if req is None or not scope.allows_facility(req.facility_id):
        raise api_error(404, "data_request_not_found", "Request not found")
    request.state.audit_patient_id = req.patient_ref
    request.state.audit_resource_id = req.id
    return req


def _error(exc: svc.DataRequestError):
    return api_error(exc.status, exc.code, exc.message)


# ---------------------------------------------------------------------------
# Desk: log and list a patient's requests
# ---------------------------------------------------------------------------
@router.post(
    "/patients/{patient_id}/data-requests",
    response_model=DataRequestRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=[
        require_action("data_request.create"),  # role first
        Depends(require_patient_access(allow_restricted=True)),
        audited(AuditAction.data_request_create, resource_type="data_request"),
    ],
)
def create_data_request(
    patient_id: uuid.UUID,
    payload: DataRequestCreate,
    db: Db,
    user: Annotated[User, Depends(get_current_user)],
) -> DataRequestRead:
    """Log a request at the desk. The due date follows the Rules (grievance:
    90-day outer limit) or the hospital's configured window."""
    patient = db.get(Patient, patient_id)
    if patient is None:
        raise api_error(404, "patient_not_found", "Patient not found")
    extra: dict = {}
    if payload.nominee is not None:
        extra["nominee"] = payload.nominee.model_dump()
    if payload.corrections:
        extra["corrections"] = [c.model_dump(mode="json") for c in payload.corrections]
    try:
        req = svc.create_request(
            db,
            patient,
            user,
            kind=payload.kind,
            verification_method=payload.verification_method,
            requester_relationship=payload.requester_relationship,
            requester_name=payload.requester_name,
            requester_contact=payload.requester_contact,
            details=payload.details,
            payload=extra or None,
            received_at=payload.received_at,
        )
    except svc.DataRequestError as exc:
        raise _error(exc) from exc
    return _read(db, req)


@router.get(
    "/patients/{patient_id}/data-requests",
    response_model=list[DataRequestRead],
    dependencies=[
        require_action("data_request.list"),  # role first
        Depends(require_patient_access(allow_restricted=True)),
        audited(AuditAction.view_data_request, resource_type="data_request"),
    ],
)
def list_patient_requests(
    patient_id: uuid.UUID,
    db: Db,
    user: Annotated[User, Depends(get_current_user)],
) -> list[DataRequestRead]:
    if db.get(Patient, patient_id) is None:
        raise api_error(404, "patient_not_found", "Patient not found")
    rows = db.execute(
        select(DataRequest)
        .where(DataRequest.patient_id == patient_id)
        .order_by(DataRequest.received_at.desc())
    ).scalars()
    return [_read(db, r) for r in rows]


# ---------------------------------------------------------------------------
# Grievance officer: the work queue
# ---------------------------------------------------------------------------
@router.get(
    "/data-requests",
    response_model=DataRequestList,
    dependencies=[require_action("data_request.list"), audited(AuditAction.view_data_request, resource_type="data_request")],
)
def list_requests(
    db: Db,
    scope: Scope,
    user: Annotated[User, Depends(get_current_user)],
    status_filter: Annotated[list[str] | None, Query(alias="status")] = None,
    kind: Annotated[list[str] | None, Query()] = None,
    overdue: bool = False,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> DataRequestList:
    """Requests at the user's facilities, the oldest due date first."""
    if not scope.facility_ids:
        return DataRequestList(total=0, items=[])
    where = [DataRequest.facility_id.in_(scope.facility_ids)]
    if status_filter:
        where.append(DataRequest.status.in_(status_filter))
    if kind:
        where.append(DataRequest.kind.in_(kind))
    if overdue:
        where += [
            DataRequest.status.in_(("received", "in_review")),
            DataRequest.due_at < datetime.now(timezone.utc),
        ]
    total = int(db.execute(select(func.count()).select_from(DataRequest).where(*where)).scalar_one())
    rows = db.execute(
        select(DataRequest)
        .where(*where)
        .order_by(DataRequest.due_at, DataRequest.id)
        .limit(limit)
        .offset(offset)
    ).scalars()
    return DataRequestList(total=total, items=[_read(db, r) for r in rows])


@router.get(
    "/data-requests/{request_id}",
    response_model=DataRequestDetail,
    dependencies=[require_action("data_request.read"), audited(AuditAction.view_data_request, resource_type="data_request", resource_param="request_id")],
)
def read_request(
    request_id: uuid.UUID,
    request: Request,
    db: Db,
    scope: Scope,
    user: Annotated[User, Depends(get_current_user)],
) -> DataRequestDetail:
    req = _request_in_scope(db, scope, request, request_id)
    detail = DataRequestDetail(**_read(db, req).model_dump())
    detail.events = [DataRequestEventRead.model_validate(e) for e in svc.events(db, req.id)]
    return detail


@router.post(
    "/data-requests/{request_id}/transition",
    response_model=TransitionResult,
    dependencies=[require_action("data_request.process"), audited(AuditAction.data_request_update, resource_type="data_request", resource_param="request_id")],
)
def transition_request(
    request_id: uuid.UUID,
    payload: DataRequestTransition,
    request: Request,
    db: Db,
    scope: Scope,
    user: Annotated[User, Depends(get_current_user)],
) -> TransitionResult:
    """Move a request to in_review, fulfilled or rejected (reason required).

    * correction: ``corrected_item_ids`` names items already corrected via
      ``PATCH /clinical-items/{id}`` (which keeps the original and the editor).
    * erasure: restricts the record, purges derived data and schedules the
      hard purge for the end of medical-record retention.
    """
    req = _request_in_scope(db, scope, request, request_id)
    try:
        result = svc.transition(
            db,
            req,
            user,
            payload.to_status,
            note=payload.note,
            corrected_item_ids=payload.corrected_item_ids,
            legal_hold=payload.legal_hold,
        )
    except svc.DataRequestError as exc:
        raise _error(exc) from exc
    return TransitionResult(request=_read(db, req), result=result)


@router.post(
    "/data-requests/{request_id}/notes",
    response_model=DataRequestDetail,
    dependencies=[require_action("data_request.process"), audited(AuditAction.data_request_update, resource_type="data_request", resource_param="request_id")],
)
def add_request_note(
    request_id: uuid.UUID,
    payload: DataRequestNote,
    request: Request,
    db: Db,
    scope: Scope,
    user: Annotated[User, Depends(get_current_user)],
) -> DataRequestDetail:
    req = _request_in_scope(db, scope, request, request_id)
    svc.add_note(db, req, user, payload.note)
    detail = DataRequestDetail(**_read(db, req).model_dump())
    detail.events = [DataRequestEventRead.model_validate(e) for e in svc.events(db, req.id)]
    return detail


# ---------------------------------------------------------------------------
# Access export (s.11)
# ---------------------------------------------------------------------------
def _export_patient(db: Session, req: DataRequest) -> Patient:
    if req.kind != "access" or req.status != "fulfilled":
        raise api_error(409, "export_not_available", "Only a fulfilled access request has an export")
    patient = db.get(Patient, req.patient_id) if req.patient_id else None
    if patient is None:
        raise api_error(410, "record_purged", "The record no longer exists")
    return patient


@router.get(
    "/data-requests/{request_id}/export",
    dependencies=[require_action("data_request.export"), audited(AuditAction.data_export, resource_type="data_request", resource_param="request_id")],
)
def export_json(
    request_id: uuid.UUID,
    request: Request,
    db: Db,
    scope: Scope,
    user: Annotated[User, Depends(get_current_user)],
) -> dict:
    """The principal's data as JSON (machine-readable copy)."""
    req = _request_in_scope(db, scope, request, request_id)
    return svc.build_export(db, _export_patient(db, req))


@router.get(
    "/data-requests/{request_id}/export.html",
    response_class=HTMLResponse,
    dependencies=[require_action("data_request.export"), audited(AuditAction.data_export, resource_type="data_request", resource_param="request_id")],
)
def export_html(
    request_id: uuid.UUID,
    request: Request,
    db: Db,
    scope: Scope,
    user: Annotated[User, Depends(get_current_user)],
) -> HTMLResponse:
    """A printable page to hand to the patient."""
    req = _request_in_scope(db, scope, request, request_id)
    page = svc.render_export_html(svc.build_export(db, _export_patient(db, req)))
    return HTMLResponse(
        page,
        headers={
            "Cache-Control": "no-store",
            "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'",
        },
    )
