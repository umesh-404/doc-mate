"""Security incidents and personal-data breaches.

Two independent clocks start when the hospital *notices* an incident
(``detected_at``):

* **CERT-In** (Directions under s.70B(6) IT Act, 28 April 2022): report the
  incident types in Annexure I within **6 hours** of noticing it, or of
  being told about it.
* **DPDP Rules 2025, rule 7** (personal-data breaches only): intimate the
  Data Protection Board **without delay**, send the detailed report within
  **72 hours** of becoming aware (or longer if the Board allows), and inform
  each affected data principal **without delay**.

``notifications_due`` turns those into a list the admin screen shows.
"without delay" has no number in the Rules; it is shown as due from the
moment of detection, which is the conservative reading.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.compliance_models import Incident, IncidentEvent
from app.db.models import AuditAction, User
from app.governance.audit import record_access

CERT_IN_HOURS = 6
BOARD_REPORT_HOURS = 72

#: CERT-In Directions 2022, Annexure I, as short codes.
CERT_IN_CATEGORIES: tuple[str, ...] = (
    "targeted_scanning",
    "compromise_of_critical_systems",
    "unauthorised_access",
    "website_defacement",
    "malicious_code",
    "attack_on_servers",
    "identity_theft_phishing",
    "denial_of_service",
    "attack_on_critical_infrastructure",
    "attack_on_applications",
    "data_breach",
    "data_leak",
    "attack_on_iot_devices",
    "attack_on_digital_payments",
    "malicious_mobile_app",
    "fake_mobile_app",
    "social_media_account_compromise",
    "attack_on_cloud",
    "attack_on_ai_ml_systems",
    "other",
)

#: Fields an update may set, with whether each is a timestamp.
UPDATABLE: dict[str, bool] = {
    "title": False,
    "description": False,
    "category": False,
    "severity": False,
    "status": False,
    "occurred_at": True,
    "personal_data_breach": False,
    "affected_principals_estimate": False,
    "data_categories": False,
    "cert_in_reported_at": True,
    "cert_in_reference": False,
    "board_intimated_at": True,
    "board_report_at": True,
    "board_reference": False,
    "principals_notified_at": True,
    "principals_notified_count": False,
    "principals_channel": False,
}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(value: datetime | None) -> datetime | None:
    if value is None or value.tzinfo is not None:
        return value
    return value.replace(tzinfo=timezone.utc)


def _clocks(incident: Incident) -> None:
    detected = _aware(incident.detected_at)
    incident.cert_in_due_at = detected + timedelta(hours=CERT_IN_HOURS)
    incident.board_report_due_at = (
        detected + timedelta(hours=BOARD_REPORT_HOURS) if incident.personal_data_breach else None
    )


def _audit(db: Session, actor: Any, action: AuditAction, incident: Incident) -> None:
    record_access(
        db,
        actor=actor,
        action=action,
        resource_type="incident",
        resource_id=incident.id,
        reason="administrative",
        details={"status": incident.status, "kind": incident.category[:32]},
    )


def create_incident(db: Session, actor: User, **fields: Any) -> Incident:
    detected = _aware(fields.pop("detected_at", None)) or _now()
    if detected > _now() + timedelta(minutes=5):
        raise ValueError("detected_at cannot be in the future")
    incident = Incident(
        id=uuid.uuid4(),
        detected_at=detected,
        reported_by_user_id=actor.id,
        status="open",
        **fields,
    )
    _clocks(incident)
    db.add(incident)
    db.flush()
    db.add(IncidentEvent(incident_id=incident.id, at=_now(), actor_user_id=actor.id, event="created"))
    _audit(db, actor, AuditAction.incident_create, incident)
    db.commit()
    db.refresh(incident)
    return incident


def update_incident(db: Session, incident: Incident, actor: User, changes: dict[str, Any], note: str | None) -> Incident:
    changed = []
    for key, value in changes.items():
        if key not in UPDATABLE:
            continue
        if UPDATABLE[key] and value is not None:
            value = _aware(value)
            if value > _now() + timedelta(minutes=5):
                raise ValueError(f"{key} cannot be in the future")
        if getattr(incident, key) != value:
            setattr(incident, key, value)
            changed.append(key)
    now = _now()
    if "status" in changed:
        if incident.status == "contained" and incident.contained_at is None:
            incident.contained_at = now
        if incident.status == "closed":
            incident.closed_at = incident.closed_at or now
            incident.contained_at = incident.contained_at or now
    _clocks(incident)
    label = ",".join(changed)[:32] or "note"
    db.add(IncidentEvent(incident_id=incident.id, at=now, actor_user_id=actor.id, event=label, note=note))
    _audit(db, actor, AuditAction.incident_update, incident)
    db.commit()
    db.refresh(incident)
    return incident


def obligations(incident: Incident, *, at: datetime | None = None) -> list[dict[str, Any]]:
    """Every reporting obligation for ``incident`` and whether it is met."""
    at = at or _now()
    detected = _aware(incident.detected_at)
    rows = [
        {
            "obligation": "cert_in_report",
            "authority": "CERT-In",
            "due_at": _aware(incident.cert_in_due_at),
            "due_rule": "within 6 hours of noticing (CERT-In Directions 2022)",
            "done_at": _aware(incident.cert_in_reported_at),
        }
    ]
    if incident.personal_data_breach:
        rows += [
            {
                "obligation": "board_intimation",
                "authority": "Data Protection Board",
                "due_at": detected,
                "due_rule": "without delay (DPDP Rules 2025, rule 7)",
                "done_at": _aware(incident.board_intimated_at),
            },
            {
                "obligation": "board_detailed_report",
                "authority": "Data Protection Board",
                "due_at": _aware(incident.board_report_due_at),
                "due_rule": "within 72 hours of becoming aware (DPDP Rules 2025, rule 7)",
                "done_at": _aware(incident.board_report_at),
            },
            {
                "obligation": "principal_notification",
                "authority": "Affected data principals",
                "due_at": detected,
                "due_rule": "without delay (DPDP Rules 2025, rule 7)",
                "done_at": _aware(incident.principals_notified_at),
            },
        ]
    for row in rows:
        row["done"] = row["done_at"] is not None
        row["overdue"] = not row["done"] and row["due_at"] is not None and row["due_at"] < at
        row["late"] = bool(row["done"] and row["due_at"] and row["done_at"] > row["due_at"])
    return rows


def notifications_due(db: Session, *, at: datetime | None = None, where: Any = None) -> list[dict[str, Any]]:
    """Open obligations across incidents that are not closed, soonest first."""
    at = at or _now()
    out: list[dict[str, Any]] = []
    stmt = select(Incident).where(Incident.status != "closed").order_by(Incident.detected_at)
    if where is not None:
        stmt = stmt.where(where)
    for incident in db.execute(stmt).scalars():
        for row in obligations(incident, at=at):
            if row["done"]:
                continue
            out.append(
                {
                    "incident_id": incident.id,
                    "title": incident.title,
                    "severity": incident.severity,
                    **row,
                    "seconds_left": int((row["due_at"] - at).total_seconds()) if row["due_at"] else None,
                }
            )
    out.sort(key=lambda r: r["due_at"] or at)
    return out


def events(db: Session, incident_id: uuid.UUID) -> list[IncidentEvent]:
    return list(
        db.execute(
            select(IncidentEvent).where(IncidentEvent.incident_id == incident_id).order_by(IncidentEvent.at)
        ).scalars()
    )
