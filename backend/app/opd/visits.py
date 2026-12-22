"""OPD visits: token allocation, the visit state machine, encounter linking.

State machine (``ALLOWED_TRANSITIONS``)::

    waiting    -> called | in_consult | no_show | cancelled
    called     -> waiting | in_consult | no_show | cancelled
    in_consult -> done
    no_show    -> waiting           (patient turned up late: re-queued)
    done, cancelled                 (terminal)

Every transition stamps its own timestamp column. Starting a consult opens an
:class:`~app.db.models.Encounter` for the visit; finishing it closes that
encounter. Starting or finishing a consult needs a doctor (or admin).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import (
    Department,
    Encounter,
    Facility,
    Patient,
    StaffAssignment,
    User,
    Visit,
    VisitStatus,
)
from app.opd.counters import next_token_number
from app.opd.errors import api_error

W, C, IC, D, N, X = (
    VisitStatus.waiting.value,
    VisitStatus.called.value,
    VisitStatus.in_consult.value,
    VisitStatus.done.value,
    VisitStatus.no_show.value,
    VisitStatus.cancelled.value,
)

ALLOWED_TRANSITIONS: dict[str, frozenset[str]] = {
    W: frozenset({C, IC, N, X}),
    C: frozenset({W, IC, N, X}),
    IC: frozenset({D}),
    N: frozenset({W}),
    D: frozenset(),
    X: frozenset(),
}

#: Statuses that still belong in today's live queue.
ACTIVE_STATUSES = (W, C, IC)
#: Statuses a patient can be "next" from.
WAITING_STATUSES = (W, C)

#: Transitions only a doctor (or admin) may perform.
DOCTOR_ONLY = frozenset({IC, D})

VISIT_SOURCES = ("walk_in", "scan_share", "import", "appointment")


def _role(user: User) -> str:
    return user.role.value if hasattr(user.role, "value") else str(user.role)


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def facility_today(facility: Facility, at: datetime | None = None) -> date:
    """The OPD day in the facility's own time zone."""
    try:
        tz = ZoneInfo(facility.timezone or "Asia/Kolkata")
    except (ZoneInfoNotFoundError, ValueError):  # pragma: no cover - validated on write
        tz = ZoneInfo("Asia/Kolkata")
    return (at or now_utc()).astimezone(tz).date()


def token_label(department: Department, number: int) -> str:
    prefix = (department.token_prefix or department.code or "T").upper()
    return f"{prefix}-{number:03d}"


@dataclass
class NewVisit:
    patient: Patient
    department: Department
    complaint: str | None = None
    assigned_doctor_id: uuid.UUID | None = None
    source: str = "walk_in"
    external_ref: str | None = None
    created_by: User | None = None
    visit_date: date | None = None


def doctor_serves_facility(db: Session, doctor_id: uuid.UUID, facility_id: uuid.UUID) -> bool:
    """An active doctor with an active assignment at ``facility_id``.

    A visit must not be routed to a doctor of another hospital: the visit
    carries the patient's name and complaint.
    """
    doctor = db.get(User, doctor_id)
    if doctor is None or not doctor.is_active or _role(doctor) != "doctor":
        return False
    return (
        db.execute(
            select(StaffAssignment.id).where(
                StaffAssignment.user_id == doctor_id,
                StaffAssignment.facility_id == facility_id,
                StaffAssignment.is_active.is_(True),
            )
        ).first()
        is not None
    )


def create_visit(db: Session, spec: NewVisit) -> Visit:
    """Register a visit and allocate its token. Caller commits.

    The token comes from :func:`app.opd.counters.next_token_number`, which is
    an atomic upsert: concurrent registrations get distinct numbers.
    """
    dept = spec.department
    facility = db.get(Facility, dept.facility_id)
    if facility is None or not dept.is_active:
        raise api_error(status.HTTP_404_NOT_FOUND, "department_not_found", "Department not found")
    if spec.patient.facility_id != dept.facility_id:
        raise api_error(
            422,
            "patient_not_in_facility",
            "The patient is registered at a different facility",
        )
    if spec.source not in VISIT_SOURCES:
        raise api_error(422, "invalid_source", f"source must be one of {', '.join(VISIT_SOURCES)}")
    day = spec.visit_date or facility_today(facility)

    existing = db.execute(
        select(Visit.id, Visit.token_label).where(
            Visit.patient_id == spec.patient.id,
            Visit.department_id == dept.id,
            Visit.visit_date == day,
            Visit.status.in_(ACTIVE_STATUSES),
        )
    ).first()
    if existing is not None:
        raise api_error(
            status.HTTP_409_CONFLICT,
            "visit_already_active",
            f"Patient already holds token {existing[1]} in this department today",
        )
    if spec.assigned_doctor_id is not None and not doctor_serves_facility(
        db, spec.assigned_doctor_id, dept.facility_id
    ):
        raise api_error(422, "invalid_doctor", "Assigned doctor not found")

    number = next_token_number(db, dept.id, day)
    visit = Visit(
        patient_id=spec.patient.id,
        facility_id=dept.facility_id,
        department_id=dept.id,
        visit_date=day,
        token_number=number,
        token_label=token_label(dept, number),
        status=W,
        source=spec.source,
        external_ref=spec.external_ref,
        complaint=spec.complaint,
        assigned_doctor_id=spec.assigned_doctor_id,
        created_by_user_id=spec.created_by.id if spec.created_by else None,
        checked_in_at=now_utc(),
    )
    db.add(visit)
    db.flush()
    return visit


def transition(
    db: Session,
    visit: Visit,
    target: str,
    actor: User,
    *,
    reason: str | None = None,
) -> Visit:
    """Move ``visit`` to ``target`` or raise 409/403. Caller commits."""
    if target not in ALLOWED_TRANSITIONS:
        raise api_error(422, "invalid_status", "Unknown visit status")
    current = visit.status
    if target not in ALLOWED_TRANSITIONS[current]:
        raise api_error(
            status.HTTP_409_CONFLICT,
            "invalid_transition",
            f"Cannot move a visit from {current} to {target}",
        )
    role = _role(actor)
    if target in DOCTOR_ONLY and role not in ("doctor", "admin"):
        raise api_error(status.HTTP_403_FORBIDDEN, "doctor_required", "Only a doctor can do this")

    at = now_utc()
    if target == C:
        visit.called_at = at
    elif target == IC:
        visit.consult_started_at = at
        if visit.assigned_doctor_id is None and role == "doctor":
            visit.assigned_doctor_id = actor.id
        _open_encounter(db, visit, actor, at)
    elif target == D:
        visit.completed_at = at
        _close_encounter(db, visit, at)
    elif target == N:
        visit.no_show_at = at
    elif target == X:
        visit.cancelled_at = at
        visit.cancel_reason = (reason or "")[:255] or None
    elif target == W:
        # Back to the queue (recalled later, or a late no-show): keep the
        # original token and check-in time so position is preserved.
        pass
    visit.status = target
    db.add(visit)
    db.flush()
    return visit


def _open_encounter(db: Session, visit: Visit, actor: User, at: datetime) -> None:
    if visit.encounter_id is not None:
        return
    practitioner = visit.assigned_doctor_id or (actor.id if _role(actor) == "doctor" else None)
    encounter = Encounter(
        patient_id=visit.patient_id,
        reason=visit.complaint,
        status="in_progress",
        occurred_at=at,
        facility_id=visit.facility_id,
        department_id=visit.department_id,
        practitioner_user_id=practitioner,
    )
    db.add(encounter)
    db.flush()
    visit.encounter_id = encounter.id


def _close_encounter(db: Session, visit: Visit, at: datetime) -> None:
    if visit.encounter_id is None:
        return
    encounter = db.get(Encounter, visit.encounter_id)
    if encounter is not None:
        encounter.status = "finished"
        encounter.ended_at = at
        db.add(encounter)
