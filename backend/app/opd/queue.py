"""Department queue views: token order, suggested order, doctor worklist.

Token order (``order=token``) is the queue as it *is*: token number ascending,
ties broken by id, so pagination is stable. Suggested order
(``order=suggested``) is a view only. It never changes token numbers or
statuses, and staff overrides (``Visit.manual_priority``) always win over the
triage suggestion. The numeric triage score is not exposed in queue responses
at all, and the public display view carries token labels only.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date

from fastapi import status
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, selectinload

from app.core.scoping import PatientScope
from app.db.models import Department, Facility, Visit
from app.opd.errors import api_error
from app.opd.visits import ACTIVE_STATUSES, WAITING_STATUSES, facility_today
from app.triage.queue import _LEVEL_RANK, score_visits


def department_in_scope(db: Session, scope: PatientScope, department_id: uuid.UUID) -> Department:
    dept = db.get(Department, department_id)
    if dept is None or dept.facility_id not in scope.facility_ids:
        raise api_error(status.HTTP_404_NOT_FOUND, "department_not_found", "Department not found")
    return dept


def department_today(db: Session, dept: Department) -> date:
    facility = db.get(Facility, dept.facility_id)
    return facility_today(facility)


def todays_active_visits(
    db: Session, scope: PatientScope, department_id: uuid.UUID | None = None
) -> list[Visit]:
    """Today's waiting/called/in-consult visits in one department or in all
    departments of the caller's facilities (each facility's own "today")."""
    if department_id is not None:
        dept = department_in_scope(db, scope, department_id)
        pairs = [(dept.facility_id, department_today(db, dept), dept.id)]
    else:
        if not scope.facility_ids:
            return []
        facilities = db.execute(
            select(Facility).where(Facility.id.in_(scope.facility_ids))
        ).scalars()
        pairs = [(f.id, facility_today(f), None) for f in facilities]
    visits: list[Visit] = []
    for facility_id, day, dept_id in pairs:
        stmt = (
            select(Visit)
            .options(selectinload(Visit.patient))
            .where(
                Visit.facility_id == facility_id,
                Visit.visit_date == day,
                Visit.status.in_(ACTIVE_STATUSES),
            )
            .order_by(Visit.token_number, Visit.id)
        )
        if dept_id is not None:
            stmt = stmt.where(Visit.department_id == dept_id)
        visits.extend(db.execute(stmt).scalars())
    return visits


@dataclass
class QueuePage:
    items: list[dict]
    total: int
    day: date


def _base_entry(visit: Visit) -> dict:
    p = visit.patient
    return {
        "visit_id": visit.id,
        "patient_id": visit.patient_id,
        "patient_name": p.full_name if p else None,
        "uhid": p.uhid if p else None,
        "age": p.age if p else None,
        "sex": (p.sex or p.gender) if p else None,
        "token_number": visit.token_number,
        "token_label": visit.token_label,
        "status": visit.status,
        "source": visit.source,
        "complaint": visit.complaint,
        "assigned_doctor_id": visit.assigned_doctor_id,
        "encounter_id": visit.encounter_id,
        "manual_priority": visit.manual_priority,
        "priority_reason": visit.priority_reason,
        "checked_in_at": visit.checked_in_at,
        "called_at": visit.called_at,
        "consult_started_at": visit.consult_started_at,
        "completed_at": visit.completed_at,
        "suggested_rank": None,
        "suggested_level": None,
        "suggestion_reason": None,
    }


def list_department_queue(
    db: Session,
    dept: Department,
    *,
    day: date | None = None,
    statuses: list[str] | None = None,
    order: str = "token",
    limit: int = 50,
    offset: int = 0,
    doctor_id: uuid.UUID | None = None,
) -> QueuePage:
    day = day or department_today(db, dept)
    where = [Visit.department_id == dept.id, Visit.visit_date == day]
    if statuses:
        where.append(Visit.status.in_(statuses))
    if doctor_id is not None:
        where.append(or_(Visit.assigned_doctor_id == doctor_id, Visit.assigned_doctor_id.is_(None)))

    total = int(db.execute(select(func.count()).select_from(Visit).where(*where)).scalar_one())

    if order == "token":
        rows = db.execute(
            select(Visit)
            .options(selectinload(Visit.patient))
            .where(*where)
            .order_by(Visit.token_number, Visit.id)
            .limit(limit)
            .offset(offset)
        ).scalars()
        return QueuePage([_base_entry(v) for v in rows], total, day)

    # Suggested order: a whole department-day is small (hundreds), so score
    # it in memory and paginate the ordered list.
    visits = list(
        db.execute(
            select(Visit)
            .options(selectinload(Visit.patient))
            .where(*where)
            .order_by(Visit.token_number, Visit.id)
        ).scalars()
    )
    items = [_base_entry(v) for v in visits]
    by_id = {it["visit_id"]: it for it in items}
    waiting = [v for v in visits if v.status in WAITING_STATUSES]
    for scored in score_visits(db, waiting):
        it = by_id[scored["visit_id"]]
        it["suggested_level"] = scored["level"]
        it["suggestion_reason"] = scored["top_reason"]
        it["_score"] = scored["score"]

    status_rank = {"in_consult": 0, "called": 1, "waiting": 1}

    def key(it: dict):
        if it["status"] not in status_rank:
            return (3, 0, 0, 0, it["token_number"])
        if it["status"] == "in_consult":
            return (0, 0, 0, 0, it["token_number"])
        manual = it["manual_priority"]
        return (
            1 if manual is not None else 2,
            manual if manual is not None else 0,
            _LEVEL_RANK.get(it["suggested_level"], 9) if manual is None else 0,
            -(it.get("_score") or 0) if manual is None else 0,
            it["token_number"],
        )

    ordered = sorted(items, key=key)
    rank = 0
    for it in ordered:
        if it["status"] in WAITING_STATUSES:
            rank += 1
            it["suggested_rank"] = rank
        it.pop("_score", None)
    return QueuePage(ordered[offset : offset + limit], total, day)


def next_waiting_patient_ids(db: Session, department_id: uuid.UUID, day: date, n: int) -> list[uuid.UUID]:
    """Patient ids of the next ``n`` waiting/called visits in token order."""
    rows = db.execute(
        select(Visit.patient_id)
        .where(
            Visit.department_id == department_id,
            Visit.visit_date == day,
            Visit.status.in_(WAITING_STATUSES),
        )
        .order_by(
            Visit.manual_priority.is_(None),
            Visit.manual_priority,
            Visit.token_number,
        )
        .limit(n)
    ).all()
    return [r[0] for r in rows]


def display_board(db: Session, dept: Department, day: date | None = None) -> dict:
    """Public counter display: token labels only (no names, no scores)."""
    day = day or department_today(db, dept)
    rows = db.execute(
        select(Visit.token_label, Visit.status)
        .where(
            Visit.department_id == dept.id,
            Visit.visit_date == day,
            Visit.status.in_(ACTIVE_STATUSES),
        )
        .order_by(Visit.token_number, Visit.id)
    ).all()
    now_serving = [label for label, st in rows if st in ("called", "in_consult")]
    up_next = [label for label, st in rows if st == "waiting"][:10]
    return {
        "department_id": dept.id,
        "department_name": dept.name,
        "date": day,
        "now_serving": now_serving,
        "up_next": up_next,
        "waiting_count": sum(1 for _, st in rows if st == "waiting"),
    }
