"""Create a facility + department and assign every user to it (dev/demo).

Facility scoping hides patients from users without an assignment, so a fresh
local database seeded with demo users needs this once. Idempotent.

    python -m scripts.seed_facility [--code GGH] [--name "Govt General Hospital"]
"""

from __future__ import annotations

import argparse

from sqlalchemy import select

from app.db.models import Department, Facility, Patient, StaffAssignment, User
from app.db.session import get_sessionmaker


def seed(code: str, name: str) -> None:
    session = get_sessionmaker()()
    try:
        facility = session.execute(select(Facility).where(Facility.code == code)).scalar_one_or_none()
        if facility is None:
            facility = Facility(name=name, code=code)
            session.add(facility)
            session.flush()
            print(f"created facility {code}")
        dept = session.execute(
            select(Department).where(Department.facility_id == facility.id, Department.code == "GEN")
        ).scalar_one_or_none()
        if dept is None:
            dept = Department(facility_id=facility.id, name="General OPD", code="GEN", token_prefix="GEN")
            session.add(dept)
            session.flush()
            print("created department GEN")
        for user in session.execute(select(User)).scalars():
            role = getattr(user.role, "value", str(user.role))
            scopes = [(None, role)] + ([(dept.id, "doctor")] if role == "doctor" else [])
            for dept_id, ctx in scopes:
                exists = session.execute(
                    select(StaffAssignment.id).where(
                        StaffAssignment.user_id == user.id,
                        StaffAssignment.facility_id == facility.id,
                        StaffAssignment.department_id.is_(None) if dept_id is None else StaffAssignment.department_id == dept_id,
                        StaffAssignment.role_context == ctx,
                    )
                ).first()
                if exists is None:
                    session.add(StaffAssignment(user_id=user.id, facility_id=facility.id, department_id=dept_id, role_context=ctx))
                    print(f"assigned {user.email} as {ctx}")
        orphans = session.execute(select(Patient).where(Patient.facility_id.is_(None))).scalars().all()
        for patient in orphans:
            patient.facility_id = facility.id
            patient.uhid = patient.uhid or f"{code}-SEED-{patient.id.hex[:8].upper()}"
        if orphans:
            print(f"attached {len(orphans)} patients")
        session.commit()
    finally:
        session.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--code", default="DEMO")
    parser.add_argument("--name", default="Demo District Hospital")
    args = parser.parse_args()
    seed(args.code, args.name)
