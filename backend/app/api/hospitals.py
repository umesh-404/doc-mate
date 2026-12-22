"""Hospital model routes: facilities, departments, staff assignments, and the
reception duplicate-patient check.

Writes to facilities, departments and assignments are admin-only. Reads are
limited to facilities the caller is assigned to (admins see all facilities;
facility metadata is not patient data).
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.scoping import PatientScope, get_patient_scope
from app.core.security import get_current_user, require_action
from app.db.models import AuditAction, Department, Facility, StaffAssignment, User
from app.db.session import get_db
from app.governance.audit import audited
from app.opd.errors import api_error
from app.opd.patients import find_duplicates, normalize_phone
from app.schemas.hospital import (
    DepartmentCreate,
    DepartmentRead,
    DepartmentUpdate,
    DuplicateCandidateRead,
    DuplicateCheckRequest,
    DuplicateCheckResponse,
    FacilityCreate,
    FacilityRead,
    FacilityUpdate,
    StaffAssignmentCreate,
    StaffAssignmentRead,
)

router = APIRouter(tags=["hospitals"])

ADMIN = "admin"


def is_admin(user: User) -> bool:
    role = user.role.value if hasattr(user.role, "value") else str(user.role)
    return role == ADMIN


def _validate_timezone(name: str) -> None:
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

    try:
        ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise api_error(422, "invalid_timezone", "Unknown IANA time zone") from exc


def _facility_or_404(db: Session, facility_id: uuid.UUID, scope: PatientScope) -> Facility:
    facility = db.get(Facility, facility_id)
    if facility is None or not (is_admin(scope.user) or facility.id in scope.facility_ids):
        raise api_error(404, "facility_not_found", "Facility not found")
    return facility


# ---------------------------------------------------------------------------
# Facilities
# ---------------------------------------------------------------------------
@router.post(
    "/facilities",
    response_model=FacilityRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=[require_action("facility.manage")],
)
def create_facility(payload: FacilityCreate, db: Annotated[Session, Depends(get_db)]) -> Facility:
    _validate_timezone(payload.timezone)
    facility = Facility(**payload.model_dump() | {"code": payload.code.upper()})
    db.add(facility)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise api_error(409, "facility_exists", "A facility with this code or HFR id exists") from exc
    db.refresh(facility)
    return facility


@router.get("/facilities", response_model=list[FacilityRead], dependencies=[require_action("facility.read")])
def list_facilities(
    db: Annotated[Session, Depends(get_db)],
    scope: Annotated[PatientScope, Depends(get_patient_scope)],
) -> list[Facility]:
    stmt = select(Facility).order_by(Facility.name, Facility.id)
    if not is_admin(scope.user):
        if not scope.facility_ids:
            return []
        stmt = stmt.where(Facility.id.in_(scope.facility_ids))
    return list(db.execute(stmt).scalars())


@router.get("/facilities/{facility_id}", response_model=FacilityRead, dependencies=[require_action("facility.read")])
def get_facility(
    facility_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    scope: Annotated[PatientScope, Depends(get_patient_scope)],
) -> Facility:
    return _facility_or_404(db, facility_id, scope)


@router.patch(
    "/facilities/{facility_id}",
    response_model=FacilityRead,
    dependencies=[require_action("facility.manage")],
)
def update_facility(
    facility_id: uuid.UUID,
    payload: FacilityUpdate,
    db: Annotated[Session, Depends(get_db)],
) -> Facility:
    facility = db.get(Facility, facility_id)
    if facility is None:
        raise api_error(404, "facility_not_found", "Facility not found")
    changes = payload.model_dump(exclude_unset=True)
    if changes.get("timezone"):
        _validate_timezone(changes["timezone"])
    for key, value in changes.items():
        setattr(facility, key, value)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise api_error(409, "facility_exists", "This HFR id is used by another facility") from exc
    db.refresh(facility)
    return facility


# ---------------------------------------------------------------------------
# Departments
# ---------------------------------------------------------------------------
@router.post(
    "/facilities/{facility_id}/departments",
    response_model=DepartmentRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=[require_action("facility.manage")],
)
def create_department(
    facility_id: uuid.UUID,
    payload: DepartmentCreate,
    db: Annotated[Session, Depends(get_db)],
) -> Department:
    if db.get(Facility, facility_id) is None:
        raise api_error(404, "facility_not_found", "Facility not found")
    dept = Department(
        facility_id=facility_id,
        name=payload.name,
        code=payload.code.upper(),
        token_prefix=(payload.token_prefix or payload.code).upper(),
    )
    db.add(dept)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise api_error(409, "department_exists", "A department with this code exists here") from exc
    db.refresh(dept)
    return dept


@router.get("/facilities/{facility_id}/departments", response_model=list[DepartmentRead], dependencies=[require_action("facility.read")])
def list_departments(
    facility_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    scope: Annotated[PatientScope, Depends(get_patient_scope)],
    include_inactive: bool = False,
) -> list[Department]:
    _facility_or_404(db, facility_id, scope)
    stmt = select(Department).where(Department.facility_id == facility_id)
    if not include_inactive:
        stmt = stmt.where(Department.is_active.is_(True))
    return list(db.execute(stmt.order_by(Department.name, Department.id)).scalars())


@router.patch(
    "/departments/{department_id}",
    response_model=DepartmentRead,
    dependencies=[require_action("facility.manage")],
)
def update_department(
    department_id: uuid.UUID,
    payload: DepartmentUpdate,
    db: Annotated[Session, Depends(get_db)],
) -> Department:
    dept = db.get(Department, department_id)
    if dept is None:
        raise api_error(404, "department_not_found", "Department not found")
    for key, value in payload.model_dump(exclude_unset=True).items():
        setattr(dept, key, value.upper() if key == "token_prefix" and value else value)
    db.commit()
    db.refresh(dept)
    return dept


# ---------------------------------------------------------------------------
# Staff assignments
# ---------------------------------------------------------------------------
@router.post(
    "/staff-assignments",
    response_model=StaffAssignmentRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=[
        require_action("staff.manage"),
        # Granting facility access (including admin self-assignment) is audited.
        audited(AuditAction.user_role_change, resource_type="staff_assignment"),
    ],
)
def create_assignment(
    payload: StaffAssignmentCreate,
    db: Annotated[Session, Depends(get_db)],
) -> StaffAssignment:
    if db.get(User, payload.user_id) is None:
        raise api_error(404, "user_not_found", "User not found")
    if db.get(Facility, payload.facility_id) is None:
        raise api_error(404, "facility_not_found", "Facility not found")
    if payload.department_id is not None:
        dept = db.get(Department, payload.department_id)
        if dept is None or dept.facility_id != payload.facility_id:
            raise api_error(422, "department_not_in_facility", "Department is not in this facility")
    existing = db.execute(
        select(StaffAssignment).where(
            StaffAssignment.user_id == payload.user_id,
            StaffAssignment.facility_id == payload.facility_id,
            StaffAssignment.department_id.is_(None)
            if payload.department_id is None
            else StaffAssignment.department_id == payload.department_id,
            StaffAssignment.role_context == payload.role_context,
        )
    ).scalar_one_or_none()
    if existing is not None:
        existing.is_active = True
        db.commit()
        db.refresh(existing)
        return existing
    row = StaffAssignment(**payload.model_dump())
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


@router.get("/staff-assignments", response_model=list[StaffAssignmentRead], dependencies=[require_action("staff.read")])
def list_assignments(
    db: Annotated[Session, Depends(get_db)],
    user: Annotated[User, Depends(get_current_user)],
    user_id: uuid.UUID | None = None,
    facility_id: uuid.UUID | None = None,
    include_inactive: bool = False,
) -> list[StaffAssignment]:
    """Admins may list anyone's assignments; others only their own."""
    stmt = select(StaffAssignment)
    if not is_admin(user):
        stmt = stmt.where(StaffAssignment.user_id == user.id)
    elif user_id is not None:
        stmt = stmt.where(StaffAssignment.user_id == user_id)
    if facility_id is not None:
        stmt = stmt.where(StaffAssignment.facility_id == facility_id)
    if not include_inactive:
        stmt = stmt.where(StaffAssignment.is_active.is_(True))
    return list(db.execute(stmt.order_by(StaffAssignment.created_at, StaffAssignment.id)).scalars())


@router.delete(
    "/staff-assignments/{assignment_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[
        require_action("staff.manage"),
        # Granting facility access (including admin self-assignment) is audited.
        audited(AuditAction.user_role_change, resource_type="staff_assignment"),
    ],
)
def deactivate_assignment(assignment_id: uuid.UUID, db: Annotated[Session, Depends(get_db)]) -> None:
    row = db.get(StaffAssignment, assignment_id)
    if row is None:
        raise api_error(404, "assignment_not_found", "Assignment not found")
    row.is_active = False
    db.commit()


# ---------------------------------------------------------------------------
# Duplicate-patient check (reception, before registering)
# ---------------------------------------------------------------------------
@router.post(
    "/patients/duplicate-check",
    response_model=DuplicateCheckResponse,
    dependencies=[
        require_action("patient.duplicate_check"),
        # Returns candidate names and dates of birth; audited.
        audited(AuditAction.list_patients, resource_type="duplicate_check"),
    ],
)
def duplicate_check(
    payload: DuplicateCheckRequest,
    db: Annotated[Session, Depends(get_db)],
    scope: Annotated[PatientScope, Depends(get_patient_scope)],
    limit: Annotated[int, Query(ge=1, le=50)] = 10,
) -> DuplicateCheckResponse:
    facility_ids = scope.facility_ids
    if payload.facility_id is not None:
        if payload.facility_id not in facility_ids:
            raise api_error(403, "facility_not_assigned", "You are not assigned to this facility")
        facility_ids = frozenset({payload.facility_id})
    candidates, elsewhere = find_duplicates(
        db,
        facility_ids,
        full_name=payload.full_name,
        date_of_birth=payload.date_of_birth,
        age=payload.age,
        phone=payload.phone,
        abha_id=payload.abha_id,
        uhid=payload.uhid,
        limit=limit,
    )
    return DuplicateCheckResponse(
        candidates=[
            DuplicateCandidateRead(
                patient_id=c.patient.id,
                facility_id=c.patient.facility_id,
                uhid=c.patient.uhid,
                full_name=c.patient.full_name,
                date_of_birth=c.patient.date_of_birth,
                age=c.patient.age,
                phone_last4=(normalize_phone(c.patient.phone) or "")[-4:] or None,
                match=c.match,
                score=c.score,
                reasons=c.reasons,
            )
            for c in candidates
        ],
        abha_registered_elsewhere=elsewhere,
    )
