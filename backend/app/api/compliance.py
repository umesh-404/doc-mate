"""Consent notice, retention and breach-incident routes (docs/COMPLIANCE.md).

The notice is not patient data (any staff role may print it). Retention and
incidents are admin-only oversight; neither returns patient content.
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from fastapi.responses import HTMLResponse
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.scoping import PatientScope, get_patient_scope
from app.core.security import get_current_user, require_action
from app.db.compliance_models import Incident
from app.db.models import AuditAction, Facility, Patient, User
from app.db.session import get_db
from app.governance import incidents as inc
from app.governance import retention
from app.governance.audit import audited, record_access
from app.governance.notice import LANGUAGES, build_notice, render_notice_html
from app.opd.errors import api_error
from app.schemas.compliance import (
    CheckpointRead,
    IncidentCreate,
    IncidentDetail,
    IncidentEventRead,
    IncidentMeta,
    IncidentRead,
    IncidentUpdate,
    NoticeRead,
    NotificationDue,
    Obligation,
    RetentionOverview,
    RetentionRunRequest,
)

router = APIRouter(tags=["compliance"])

Db = Annotated[Session, Depends(get_db)]
Scope = Annotated[PatientScope, Depends(get_patient_scope)]
Lang = Annotated[str, Query(pattern="^(en|hi|ta|te)$")]


def _hospital(db: Session, facility_id: uuid.UUID | None) -> str | None:
    if facility_id is None:
        return None
    facility = db.get(Facility, facility_id)
    return facility.name if facility else None


# ---------------------------------------------------------------------------
# Consent notice (DPDP Rules rule 3)
# ---------------------------------------------------------------------------
@router.get("/consent/notice", response_model=NoticeRead)
def consent_notice(
    db: Db,
    user: Annotated[User, require_action("consent.notice")],
    lang: Lang = "en",
    facility_id: uuid.UUID | None = None,
) -> NoticeRead:
    notice = build_notice(lang, hospital=_hospital(db, facility_id))
    return NoticeRead(
        version=notice.version,
        language=notice.language,
        review_status=notice.review_status,
        languages=list(LANGUAGES),
        content=notice.content,
    )


@router.get("/consent/notice.html", response_class=HTMLResponse)
def consent_notice_html(
    db: Db,
    user: Annotated[User, require_action("consent.notice")],
    lang: Lang = "en",
    facility_id: uuid.UUID | None = None,
) -> HTMLResponse:
    """Printable notice to read and sign at the desk."""
    notice = build_notice(lang, hospital=_hospital(db, facility_id))
    return HTMLResponse(
        render_notice_html(notice),
        headers={"Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'"},
    )


# ---------------------------------------------------------------------------
# Retention
# ---------------------------------------------------------------------------
@router.get(
    "/admin/retention",
    response_model=RetentionOverview,
    dependencies=[require_action("retention.read"), audited(AuditAction.view_retention, resource_type="retention")],
)
def retention_overview(
    db: Db,
    user: Annotated[User, Depends(get_current_user)],
) -> RetentionOverview:
    """Policy, what the next run would purge, and the audit checkpoints."""
    preview = retention.run_retention(db, dry_run=True, delete_object=lambda _k: None, put_object=lambda *_a: None)
    restricted = db.execute(
        select(func.count()).select_from(Patient).where(Patient.restricted_at.is_not(None))
    ).scalar_one()
    holds = db.execute(
        select(func.count()).select_from(Patient).where(Patient.legal_hold.is_(True))
    ).scalar_one()
    return RetentionOverview(
        policy=retention.policy(),
        preview=preview,
        checkpoints=[CheckpointRead.model_validate(c) for c in retention.checkpoints(db)],
        restricted_records=int(restricted),
        legal_holds=int(holds),
    )


@router.post("/admin/retention/run")
def retention_run(
    db: Db,
    user: Annotated[User, require_action("retention.run")],
    payload: RetentionRunRequest | None = None,
) -> dict:
    """Run the retention pass now (``dry_run`` defaults to true)."""
    body = payload or RetentionRunRequest()
    report = retention.run_retention(db, dry_run=body.dry_run, actor=user)
    record_access(
        db,
        actor=user,
        action=AuditAction.view_retention,
        resource_type="retention",
        reason="administrative",
        details={"mode": "dry_run" if body.dry_run else "purge", "count": report["patients_purged"]},
    )
    db.commit()
    return report


# ---------------------------------------------------------------------------
# Incidents (CERT-In 6 h; DPDP Rules rule 7)
# ---------------------------------------------------------------------------
def _incident_filter(scope: PatientScope):
    """Hospital-wide incidents (no facility) plus those at the admin's facilities."""
    return or_(Incident.facility_id.is_(None), Incident.facility_id.in_(scope.facility_ids or {uuid.UUID(int=0)}))


def _incident(db: Session, scope: PatientScope, incident_id: uuid.UUID) -> Incident:
    incident = db.get(Incident, incident_id)
    if incident is None or (incident.facility_id is not None and not scope.allows_facility(incident.facility_id)):
        raise api_error(404, "incident_not_found", "Incident not found")
    return incident


def _incident_read(incident: Incident, cls=IncidentRead):
    out = cls.model_validate(incident)
    out.obligations = [Obligation(**o) for o in inc.obligations(incident)]
    return out


@router.get("/incidents/meta", response_model=IncidentMeta)
def incident_meta(user: Annotated[User, require_action("incident.read")]) -> IncidentMeta:
    return IncidentMeta(
        categories=list(inc.CERT_IN_CATEGORIES),
        cert_in_hours=inc.CERT_IN_HOURS,
        board_report_hours=inc.BOARD_REPORT_HOURS,
    )


@router.get(
    "/incidents/notifications-due",
    response_model=list[NotificationDue],
    dependencies=[require_action("incident.read"), audited(AuditAction.view_incident, resource_type="incident")],
)
def notifications_due(
    db: Db, scope: Scope, user: Annotated[User, Depends(get_current_user)]
) -> list[NotificationDue]:
    """Every unmet reporting obligation of open incidents, soonest first."""
    return [NotificationDue(**row) for row in inc.notifications_due(db, where=_incident_filter(scope))]


@router.post(
    "/incidents",
    response_model=IncidentRead,
    status_code=201,
    dependencies=[require_action("incident.manage"), audited(AuditAction.incident_create, resource_type="incident")],
)
def create_incident(
    payload: IncidentCreate, db: Db, scope: Scope, user: Annotated[User, Depends(get_current_user)]
) -> IncidentRead:
    if payload.facility_id is not None and not scope.allows_facility(payload.facility_id):
        raise api_error(404, "facility_not_found", "Facility not found")
    if payload.category not in inc.CERT_IN_CATEGORIES:
        raise api_error(422, "unknown_category", "Use a CERT-In category from /incidents/meta")
    try:
        incident = inc.create_incident(db, user, **payload.model_dump())
    except ValueError as exc:
        raise api_error(422, "invalid_time", str(exc)) from exc
    return _incident_read(incident)


@router.get(
    "/incidents",
    response_model=list[IncidentRead],
    dependencies=[require_action("incident.read"), audited(AuditAction.view_incident, resource_type="incident")],
)
def list_incidents(
    db: Db,
    scope: Scope,
    user: Annotated[User, Depends(get_current_user)],
    include_closed: bool = False,
) -> list[IncidentRead]:
    stmt = select(Incident).where(_incident_filter(scope)).order_by(Incident.detected_at.desc()).limit(200)
    if not include_closed:
        stmt = stmt.where(Incident.status != "closed")
    return [_incident_read(i) for i in db.execute(stmt).scalars()]


@router.get(
    "/incidents/{incident_id}",
    response_model=IncidentDetail,
    dependencies=[require_action("incident.read"), audited(AuditAction.view_incident, resource_type="incident", resource_param="incident_id")],
)
def read_incident(
    incident_id: uuid.UUID, db: Db, scope: Scope, user: Annotated[User, Depends(get_current_user)]
) -> IncidentDetail:
    incident = _incident(db, scope, incident_id)
    out = _incident_read(incident, IncidentDetail)
    out.events = [IncidentEventRead.model_validate(e) for e in inc.events(db, incident.id)]
    return out


@router.patch(
    "/incidents/{incident_id}",
    response_model=IncidentDetail,
    dependencies=[require_action("incident.manage"), audited(AuditAction.incident_update, resource_type="incident", resource_param="incident_id")],
)
def update_incident(
    incident_id: uuid.UUID,
    payload: IncidentUpdate,
    db: Db,
    scope: Scope,
    user: Annotated[User, Depends(get_current_user)],
) -> IncidentDetail:
    """Record reports sent, notifications made and status changes."""
    incident = _incident(db, scope, incident_id)
    changes = payload.model_dump(exclude_unset=True, exclude={"note"})
    if "category" in changes and changes["category"] not in inc.CERT_IN_CATEGORIES:
        raise api_error(422, "unknown_category", "Use a CERT-In category from /incidents/meta")
    try:
        inc.update_incident(db, incident, user, changes, payload.note)
    except ValueError as exc:
        raise api_error(422, "invalid_time", str(exc)) from exc
    out = _incident_read(incident, IncidentDetail)
    out.events = [IncidentEventRead.model_validate(e) for e in inc.events(db, incident.id)]
    return out
