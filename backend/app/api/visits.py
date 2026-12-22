"""OPD visit routes: register a token, move it through the visit states, set
a staff priority override, and the doctor's own worklist.

State machine and token allocation live in :mod:`app.opd.visits`. Every
change that can alter who is next also asks the worker to pre-generate the
summaries of the next few waiting patients (app.workers.tasks).
"""

from __future__ import annotations

import csv
import io
import uuid
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status
from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.core.scoping import PatientScope, check_patient_access, get_patient_scope
from app.core.security import require_role
from app.db.models import (
    AuditAction,
    Department,
    Facility,
    Patient,
    StaffAssignment,
    TokenCounter,
    UserRole,
    Visit,
)
from app.db.session import get_db
from app.governance.audit import audited
from app.opd.errors import api_error
from app.opd.queue import department_in_scope, department_today
from app.opd.visits import (
    ACTIVE_STATUSES,
    NewVisit,
    create_visit,
    doctor_serves_facility,
    facility_today,
    token_label,
    transition,
)
from app.schemas.visit import (
    ImportResult,
    ImportRowError,
    VisitAssign,
    VisitCreate,
    VisitPriority,
    VisitRead,
    VisitTransition,
    WorklistItem,
)
from app.workers.tasks import enqueue_pregeneration

router = APIRouter(tags=["visits"])

STAFF = (UserRole.reception, UserRole.doctor, "admin")
FRONT_DESK = (UserRole.reception, "admin")

MAX_IMPORT_BYTES = 1_000_000
MAX_IMPORT_ROWS = 2000


def _visit_in_scope(db: Session, scope: PatientScope, visit_id: uuid.UUID) -> Visit:
    visit = db.get(Visit, visit_id)
    if visit is None or visit.facility_id not in scope.facility_ids:
        raise api_error(404, "visit_not_found", "Visit not found")
    return visit


def _commit_or_conflict(db: Session) -> None:
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise api_error(
            status.HTTP_409_CONFLICT,
            "visit_conflict",
            "The patient already holds an active token in this department today",
        ) from exc


@router.post(
    "/visits",
    response_model=VisitRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_role(*FRONT_DESK))],
)
def register_visit(
    payload: VisitCreate,
    db: Annotated[Session, Depends(get_db)],
    scope: Annotated[PatientScope, Depends(get_patient_scope)],
) -> Visit:
    """Reception: register today's visit and allocate the department token."""
    patient = check_patient_access(db, scope, payload.patient_id)
    dept = department_in_scope(db, scope, payload.department_id)
    visit = create_visit(
        db,
        NewVisit(
            patient=patient,
            department=dept,
            complaint=payload.complaint,
            assigned_doctor_id=payload.assigned_doctor_id,
            source=payload.source,
            external_ref=payload.external_ref,
            created_by=scope.user,
        ),
    )
    enqueue_pregeneration(db, dept.id, visit.visit_date)
    _commit_or_conflict(db)
    db.refresh(visit)
    return visit


def _worklist_item(visit: Visit) -> WorklistItem:
    item = WorklistItem.model_validate(visit)
    p = visit.patient
    if p is not None:
        item.patient_name = p.full_name
        item.uhid = p.uhid
        item.age = p.age
        item.sex = p.sex or p.gender
    return item


@router.get(
    "/visits/worklist",
    response_model=list[WorklistItem],
    dependencies=[
        Depends(require_role(UserRole.doctor, "admin")),
        # The rows carry patient names, so each read is audited (no single
        # patient: the row names the worklist as the resource).
        audited(AuditAction.list_patients, resource_type="worklist"),
    ],
)
def my_worklist(
    db: Annotated[Session, Depends(get_db)],
    scope: Annotated[PatientScope, Depends(get_patient_scope)],
    day: Annotated[date | None, Query(alias="date")] = None,
    include_unassigned: bool = True,
    include_finished: bool = False,
) -> list[WorklistItem]:
    """Doctor: my queue for today, in token order.

    Visits assigned to me anywhere in my facilities, plus (by default)
    unassigned visits in departments I am assigned to as a doctor. Each row
    carries the patient's name, UHID, age and sex.
    """
    me = scope.user
    if not scope.facility_ids:
        return []
    my_departments = [
        r[0]
        for r in db.execute(
            select(StaffAssignment.department_id).where(
                StaffAssignment.user_id == me.id,
                StaffAssignment.is_active.is_(True),
                StaffAssignment.role_context == "doctor",
                StaffAssignment.department_id.is_not(None),
            )
        ).all()
    ]
    who = [Visit.assigned_doctor_id == me.id]
    if include_unassigned and my_departments:
        who.append(
            (Visit.assigned_doctor_id.is_(None)) & (Visit.department_id.in_(my_departments))
        )
    stmt = (
        select(Visit)
        .options(selectinload(Visit.patient))
        .where(Visit.facility_id.in_(scope.facility_ids), or_(*who))
    )
    if day is not None:
        stmt = stmt.where(Visit.visit_date == day)
    else:
        # Each facility's own "today".
        days = {
            facility_today(f)
            for f in db.execute(select(Facility).where(Facility.id.in_(scope.facility_ids))).scalars()
        }
        stmt = stmt.where(Visit.visit_date.in_(days))
    if not include_finished:
        stmt = stmt.where(Visit.status.in_(ACTIVE_STATUSES))
    stmt = stmt.order_by(Visit.visit_date, Visit.token_number, Visit.id)
    return [_worklist_item(v) for v in db.execute(stmt).scalars()]


@router.get("/visits/{visit_id}", response_model=VisitRead, dependencies=[Depends(require_role(*STAFF))])
def get_visit(
    visit_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    scope: Annotated[PatientScope, Depends(get_patient_scope)],
) -> Visit:
    return _visit_in_scope(db, scope, visit_id)


@router.post("/visits/{visit_id}/status", response_model=VisitRead, dependencies=[Depends(require_role(*STAFF))])
def change_status(
    visit_id: uuid.UUID,
    payload: VisitTransition,
    db: Annotated[Session, Depends(get_db)],
    scope: Annotated[PatientScope, Depends(get_patient_scope)],
) -> Visit:
    """Move a visit through waiting -> called -> in_consult -> done (or
    no_show / cancelled). Starting a consult opens an Encounter."""
    visit = _visit_in_scope(db, scope, visit_id)
    transition(db, visit, payload.status, scope.user, reason=payload.reason)
    enqueue_pregeneration(db, visit.department_id, visit.visit_date)
    _commit_or_conflict(db)
    db.refresh(visit)
    return visit


@router.post("/visits/{visit_id}/priority", response_model=VisitRead, dependencies=[Depends(require_role(*STAFF))])
def set_priority(
    visit_id: uuid.UUID,
    payload: VisitPriority,
    db: Annotated[Session, Depends(get_db)],
    scope: Annotated[PatientScope, Depends(get_patient_scope)],
) -> Visit:
    """Staff override of the suggested order (lower = sooner; null clears)."""
    visit = _visit_in_scope(db, scope, visit_id)
    if visit.status not in ("waiting", "called"):
        raise api_error(409, "visit_not_waiting", "Only waiting visits can be prioritised")
    visit.manual_priority = payload.manual_priority
    visit.priority_reason = payload.reason if payload.manual_priority is not None else None
    enqueue_pregeneration(db, visit.department_id, visit.visit_date)
    db.commit()
    db.refresh(visit)
    return visit


@router.post("/visits/{visit_id}/assign", response_model=VisitRead, dependencies=[Depends(require_role(*STAFF))])
def assign_doctor(
    visit_id: uuid.UUID,
    payload: VisitAssign,
    db: Annotated[Session, Depends(get_db)],
    scope: Annotated[PatientScope, Depends(get_patient_scope)],
) -> Visit:
    visit = _visit_in_scope(db, scope, visit_id)
    if visit.status not in ACTIVE_STATUSES:
        raise api_error(409, "visit_closed", "This visit is finished")
    if payload.doctor_id is not None and not doctor_serves_facility(
        db, payload.doctor_id, visit.facility_id
    ):
        raise api_error(422, "invalid_doctor", "Doctor not found")
    visit.assigned_doctor_id = payload.doctor_id
    db.commit()
    db.refresh(visit)
    return visit


# ---------------------------------------------------------------------------
# CSV token import
# ---------------------------------------------------------------------------
@router.post(
    "/departments/{department_id}/visits/import",
    response_model=ImportResult,
    dependencies=[Depends(require_role(*FRONT_DESK))],
)
async def import_visits(
    department_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    scope: Annotated[PatientScope, Depends(get_patient_scope)],
    file: Annotated[UploadFile, File()],
    dry_run: bool = False,
) -> ImportResult:
    """Import today's tokens from CSV (e.g. an HMIS or Scan and Share export).

    Columns (header row required): one of ``patient_id``, ``uhid`` or
    ``abha_id`` to identify an already-registered patient, plus optional
    ``complaint``, ``source`` (default ``import``), ``external_ref``.
    Rows that fail are reported and skipped; the rest are imported in token
    order. ``dry_run=true`` validates and predicts tokens without saving or
    consuming any token number.
    """
    raw = await file.read(MAX_IMPORT_BYTES + 1)
    if len(raw) > MAX_IMPORT_BYTES:
        raise api_error(413, "file_too_large", "CSV must be under 1 MB")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise api_error(422, "invalid_encoding", "CSV must be UTF-8") from exc
    return _import_rows(db, scope, department_id, text, dry_run)


def _import_rows(
    db: Session, scope: PatientScope, department_id: uuid.UUID, text: str, dry_run: bool
) -> ImportResult:
    dept = department_in_scope(db, scope, department_id)
    reader = csv.DictReader(io.StringIO(text))
    headers = {h.strip().lower() for h in (reader.fieldnames or [])}
    if not headers & {"patient_id", "uhid", "abha_id"}:
        raise api_error(422, "missing_columns", "CSV needs a patient_id, uhid or abha_id column")

    result = ImportResult(dry_run=dry_run, created=0)
    day = department_today(db, dept)
    planned: set[uuid.UUID] = set()
    next_token = (
        db.execute(
            select(TokenCounter.last_value).where(
                TokenCounter.department_id == dept.id, TokenCounter.counter_date == day
            )
        ).scalar()
        or 0
    )
    for index, row in enumerate(reader, start=2):  # row 1 is the header
        if index - 1 > MAX_IMPORT_ROWS:
            result.errors.append(ImportRowError(row=index, code="too_many_rows", message=f"Only {MAX_IMPORT_ROWS} rows are read"))
            break
        row = {(k or "").strip().lower(): (v or "").strip() for k, v in row.items()}
        patient = _resolve_patient(db, dept, row)
        if patient is None:
            result.errors.append(ImportRowError(row=index, code="patient_not_found", message="No registered patient matches this row"))
            continue
        if dry_run:
            # Validate only: nothing is written and no token is consumed.
            active = db.execute(
                select(Visit.id).where(
                    Visit.patient_id == patient.id,
                    Visit.department_id == dept.id,
                    Visit.visit_date == day,
                    Visit.status.in_(ACTIVE_STATUSES),
                )
            ).first()
            if active is not None or patient.id in planned:
                result.errors.append(ImportRowError(row=index, code="visit_already_active", message="Patient already has an active token"))
                continue
            planned.add(patient.id)
            next_token += 1
            result.tokens.append(token_label(dept, next_token))
            result.created += 1
            continue
        try:
            with db.begin_nested():
                visit = create_visit(
                    db,
                    NewVisit(
                        patient=patient,
                        department=dept,
                        complaint=row.get("complaint") or None,
                        source=row.get("source") or "import",
                        external_ref=(row.get("external_ref") or None),
                        created_by=scope.user,
                    ),
                )
                result.tokens.append(visit.token_label)
                result.created += 1
        except IntegrityError:
            result.errors.append(ImportRowError(row=index, code="visit_conflict", message="Patient already has an active token"))
        except HTTPException as exc:  # api_error from create_visit
            detail = exc.detail if isinstance(exc.detail, dict) else {}
            result.errors.append(
                ImportRowError(
                    row=index,
                    code=detail.get("code", "invalid_row"),
                    message=detail.get("message", "Invalid row"),
                )
            )
    if dry_run:
        return result
    if result.created:
        enqueue_pregeneration(db, dept.id, department_today(db, dept))
    db.commit()
    return result


def _resolve_patient(db: Session, dept: Department, row: dict) -> Patient | None:
    in_facility = Patient.facility_id == dept.facility_id
    if row.get("patient_id"):
        try:
            pid = uuid.UUID(row["patient_id"])
        except ValueError:
            return None
        p = db.get(Patient, pid)
        return p if p is not None and p.facility_id == dept.facility_id else None
    if row.get("uhid"):
        return db.execute(select(Patient).where(in_facility, Patient.uhid == row["uhid"])).scalar_one_or_none()
    if row.get("abha_id"):
        return db.execute(select(Patient).where(in_facility, Patient.abha_id == row["abha_id"])).scalar_one_or_none()
    return None
