"""Patient identity within a facility: facility resolution, UHID, duplicates."""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timezone

from fastapi import status
from rapidfuzz import fuzz, utils
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.scoping import PatientScope
from app.db.models import Facility, Patient
from app.opd.counters import next_facility_sequence
from app.opd.errors import api_error

#: Name similarity (rapidfuzz WRatio, 0-100) treated as "same name".
NAME_STRONG = 90
#: Weaker name similarity that still counts when phone or DOB also match.
NAME_WEAK = 75
#: Largest candidate pool scored per check (bounded work per request).
CANDIDATE_LIMIT = 500


def resolve_facility(
    db: Session, scope: PatientScope, requested: uuid.UUID | None
) -> Facility:
    """Pick the facility a new patient/visit belongs to.

    An explicit ``requested`` id must be in the caller's scope. Without one the
    caller must be assigned to exactly one facility.
    """
    if requested is not None:
        if requested not in scope.facility_ids:
            raise api_error(
                status.HTTP_403_FORBIDDEN,
                "facility_not_assigned",
                "You are not assigned to this facility",
            )
        facility = db.get(Facility, requested)
    elif len(scope.facility_ids) == 1:
        facility = db.get(Facility, next(iter(scope.facility_ids)))
    elif not scope.facility_ids:
        raise api_error(
            status.HTTP_403_FORBIDDEN,
            "no_facility_assignment",
            "Your account is not assigned to any facility",
        )
    else:
        raise api_error(
            422,
            "facility_required",
            "Choose the facility (you are assigned to more than one)",
        )
    if facility is None or not facility.is_active:
        raise api_error(status.HTTP_404_NOT_FOUND, "facility_not_found", "Facility not found")
    return facility


def generate_uhid(db: Session, facility: Facility, today: date | None = None) -> str:
    """Generate a facility UHID such as ``GGH-2026-000123`` (race-safe)."""
    year = (today or datetime.now(timezone.utc).date()).year
    seq = next_facility_sequence(db, facility.id, "uhid")
    return f"{facility.code}-{year}-{seq:06d}"


def normalize_phone(phone: str | None) -> str | None:
    """Digits only, last 10 (drops +91 / leading 0)."""
    if not phone:
        return None
    digits = re.sub(r"\D", "", phone)
    return digits[-10:] if len(digits) >= 10 else (digits or None)


@dataclass
class DuplicateCandidate:
    patient: Patient
    match: str  # exact_abha | exact_uhid | likely | possible
    score: int
    reasons: list[str] = field(default_factory=list)


def _age_on(dob: date, today: date) -> int:
    return today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day))


def find_duplicates(
    db: Session,
    facility_ids: frozenset[uuid.UUID],
    *,
    full_name: str | None = None,
    date_of_birth: date | None = None,
    age: int | None = None,
    phone: str | None = None,
    abha_id: str | None = None,
    uhid: str | None = None,
    limit: int = 10,
) -> tuple[list[DuplicateCandidate], bool]:
    """Return (in-scope candidates, abha_registered_elsewhere).

    Exact ABHA/UHID matches come first, then fuzzy name + DOB/phone matches.
    Only patients in ``facility_ids`` are returned; an ABHA match outside the
    caller's scope is reported as a boolean so no other-facility PHI leaks.
    """
    out: dict[uuid.UUID, DuplicateCandidate] = {}
    abha_elsewhere = False
    if not facility_ids:
        return [], False
    in_scope = Patient.facility_id.in_(facility_ids)

    if abha_id:
        for p in db.execute(select(Patient).where(Patient.abha_id == abha_id.strip())).scalars():
            if p.facility_id in facility_ids:
                out[p.id] = DuplicateCandidate(p, "exact_abha", 100, ["Same ABHA number"])
            else:
                abha_elsewhere = True
    if uhid:
        for p in db.execute(
            select(Patient).where(in_scope, Patient.uhid == uhid.strip())
        ).scalars():
            out.setdefault(p.id, DuplicateCandidate(p, "exact_uhid", 100, ["Same UHID"]))

    phone_n = normalize_phone(phone)
    name = (full_name or "").strip()
    if name or phone_n or date_of_birth:
        conds = []
        if date_of_birth:
            conds.append(Patient.date_of_birth == date_of_birth)
        if phone_n and len(phone_n) >= 6:
            conds.append(Patient.phone.like(f"%{phone_n[-6:]}"))
        if name:
            first = utils.default_process(name).split(" ")[0] if utils.default_process(name) else ""
            if first:
                conds.append(func.lower(Patient.full_name).like(f"%{first[:4]}%"))
        candidates = db.execute(
            select(Patient).where(in_scope, or_(*conds)).limit(CANDIDATE_LIMIT)
        ).scalars()
        today = datetime.now(timezone.utc).date()
        for p in candidates:
            if p.id in out:
                continue
            reasons: list[str] = []
            name_score = (
                int(fuzz.WRatio(name, p.full_name, processor=utils.default_process))
                if name
                else 0
            )
            phone_match = bool(phone_n) and normalize_phone(p.phone) == phone_n
            dob_match = bool(date_of_birth) and p.date_of_birth == date_of_birth
            age_compatible = True
            if date_of_birth and p.date_of_birth and not dob_match:
                age_compatible = False
            elif age is not None and p.age is not None and abs(age - p.age) > 2:
                age_compatible = False
            elif date_of_birth and p.age is not None and abs(_age_on(date_of_birth, today) - p.age) > 2:
                age_compatible = False
            if name_score >= NAME_STRONG:
                reasons.append("Very similar name")
            elif name_score >= NAME_WEAK:
                reasons.append("Similar name")
            if phone_match:
                reasons.append("Same phone number")
            if dob_match:
                reasons.append("Same date of birth")

            match: str | None = None
            if name_score >= NAME_WEAK and (phone_match or dob_match):
                match = "likely"
            elif name_score >= NAME_STRONG and age_compatible:
                match = "possible"
            elif phone_match and dob_match:
                match = "possible"
            if match is None:
                continue
            score = name_score + (15 if phone_match else 0) + (15 if dob_match else 0)
            out[p.id] = DuplicateCandidate(p, match, min(score, 99), reasons)

    rank = {"exact_abha": 0, "exact_uhid": 1, "likely": 2, "possible": 3}
    ordered = sorted(out.values(), key=lambda c: (rank[c.match], -c.score, str(c.patient.id)))
    return ordered[:limit], abha_elsewhere


def assign_new_patient_identity(
    db: Session,
    scope: PatientScope,
    patient: Patient,
    requested_facility_id: uuid.UUID | None,
) -> None:
    """Attach a new patient to a facility and give it a unique UHID.

    Raises 409 when a supplied UHID is already used in the facility.
    """
    facility = resolve_facility(db, scope, requested_facility_id)
    patient.facility_id = facility.id
    if patient.uhid:
        patient.uhid = patient.uhid.strip()
        clash = db.execute(
            select(Patient.id).where(
                Patient.facility_id == facility.id, Patient.uhid == patient.uhid
            )
        ).first()
        if clash is not None:
            raise api_error(
                status.HTTP_409_CONFLICT,
                "uhid_exists",
                "This UHID is already registered at this facility",
            )
    else:
        patient.uhid = generate_uhid(db, facility)
    if patient.abha_id:
        clash = db.execute(
            select(Patient.id).where(Patient.abha_id == patient.abha_id.strip())
        ).first()
        if clash is not None:
            raise api_error(
                status.HTTP_409_CONFLICT,
                "abha_exists",
                "This ABHA number is already registered; use the duplicate check",
            )
