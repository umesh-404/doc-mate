"""Data-principal requests (DPDP Act 2023 ss.11-14; DPDP Rules 2025 rule 14).

Lifecycle: ``received`` -> ``in_review`` -> ``fulfilled`` | ``rejected``.
A request may also be rejected straight from ``received`` (for example when
identity cannot be verified). Rejection needs a reason the hospital can
give the principal. Every change appends a :class:`DataRequestEvent` and an
audit row in the same transaction.

Due dates: Rule 14(3) sets an outer limit of 90 days for responding to
grievances; the Rules give no number for the other rights, so the hospital
configures one (``DATA_REQUEST_DUE_DAYS``, default 30, never above 90).
"""

from __future__ import annotations

import html
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.compliance_models import DataRequest, DataRequestEvent
from app.db.models import (
    AuditAction,
    AuditLog,
    ClinicalItem,
    Consent,
    Document,
    Facility,
    Patient,
    ReviewStatus,
    Summary,
    User,
    Visit,
)
from app.governance.audit import record_access
from app.governance.erasure import restrict_patient

#: The Rule 14(3) outer limit for grievances, in days.
GRIEVANCE_OUTER_LIMIT_DAYS = 90

TRANSITIONS: dict[str, frozenset[str]] = {
    "received": frozenset({"in_review", "rejected"}),
    "in_review": frozenset({"fulfilled", "rejected"}),
    "fulfilled": frozenset(),
    "rejected": frozenset(),
}

RELATIONSHIPS = ("self", "parent", "guardian", "nominee", "other")


class DataRequestError(ValueError):
    def __init__(self, code: str, message: str, status: int = 409) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(value: datetime | None) -> datetime | None:
    if value is None or value.tzinfo is not None:
        return value
    return value.replace(tzinfo=timezone.utc)


def compute_due(kind: str, received_at: datetime) -> tuple[datetime, str]:
    """``(due_at, basis)`` for a request of ``kind`` received at ``received_at``."""
    received_at = _aware(received_at) or _now()
    if kind == "grievance":
        days = min(max(1, int(settings.grievance_due_days)), GRIEVANCE_OUTER_LIMIT_DAYS)
        return received_at + timedelta(days=days), "dpdp_rule_14_3"
    days = min(max(1, int(settings.data_request_due_days)), GRIEVANCE_OUTER_LIMIT_DAYS)
    return received_at + timedelta(days=days), "hospital_policy"


def _role(user: Any) -> str | None:
    role = getattr(user, "role", None)
    return str(getattr(role, "value", role)) if role is not None else None


def _event(db: Session, req: DataRequest, actor: Any, event: str, *, frm=None, to=None, note=None) -> None:
    db.add(
        DataRequestEvent(
            request_id=req.id,
            at=_now(),
            actor_user_id=getattr(actor, "id", None),
            actor_role=_role(actor),
            event=event,
            from_status=frm,
            to_status=to,
            note=(note or None),
        )
    )


def _audit(db: Session, actor: Any, action: AuditAction, req: DataRequest, **details: Any) -> None:
    record_access(
        db,
        actor=actor,
        action=action,
        resource_type="data_request",
        resource_id=req.id,
        patient_id=req.patient_ref,
        reason="patient_request",
        details={"kind": req.kind, "status": req.status, **details},
    )


def create_request(
    db: Session,
    patient: Patient,
    actor: User,
    *,
    kind: str,
    verification_method: str,
    requester_relationship: str = "self",
    requester_name: str | None = None,
    requester_contact: str | None = None,
    details: str | None = None,
    payload: dict | None = None,
    received_at: datetime | None = None,
) -> DataRequest:
    """Log a request at the desk. Commits with its event and audit row."""
    received = _aware(received_at) or _now()
    if received > _now() + timedelta(minutes=5):
        raise DataRequestError("received_in_future", "received_at cannot be in the future", 422)
    due_at, basis = compute_due(kind, received)
    req = DataRequest(
        id=uuid.uuid4(),
        patient_id=patient.id,
        patient_ref=patient.id,
        facility_id=patient.facility_id,
        kind=kind,
        status="received",
        requester_relationship=requester_relationship,
        requester_name=requester_name,
        requester_contact=requester_contact,
        verification_method=verification_method,
        details=details,
        payload=payload,
        received_at=received,
        due_at=due_at,
        due_basis=basis,
        logged_by_user_id=actor.id,
    )
    db.add(req)
    db.flush()
    _event(db, req, actor, "created", to="received")
    _audit(db, actor, AuditAction.data_request_create, req)
    db.commit()
    db.refresh(req)
    return req


def _validate_corrections(db: Session, req: DataRequest, item_ids: list[uuid.UUID]) -> list[str]:
    """Each corrected item must belong to the patient and have been edited
    (through PATCH /clinical-items/{id}, which keeps the original values and
    the editor) on or after the day the request was received."""
    if not item_ids:
        raise DataRequestError(
            "corrections_required",
            "Name the clinical items corrected through the review screen",
            422,
        )
    received = _aware(req.received_at)
    out: list[str] = []
    for item_id in item_ids:
        item = db.get(ClinicalItem, item_id)
        if item is None or item.patient_id != req.patient_id:
            raise DataRequestError("item_not_found", "Item not found for this patient", 404)
        edited_at = _aware(item.verified_at)
        if (
            item.review_status != ReviewStatus.edited.value
            or item.original_values is None
            or edited_at is None
            or (received is not None and edited_at < received - timedelta(days=1))
        ):
            raise DataRequestError(
                "item_not_corrected", "Correct the item through the review screen first", 409
            )
        out.append(str(item.id))
    return out


def transition(
    db: Session,
    req: DataRequest,
    actor: User,
    to_status: str,
    *,
    note: str | None = None,
    corrected_item_ids: list[uuid.UUID] | None = None,
    legal_hold: bool = False,
) -> dict[str, Any]:
    """Move a request on. Commits. Returns kind-specific results."""
    if to_status not in TRANSITIONS.get(req.status, frozenset()):
        raise DataRequestError(
            "invalid_transition", f"Cannot move a {req.status} request to {to_status}"
        )
    if to_status == "rejected" and not (note or "").strip():
        raise DataRequestError("reason_required", "Give the reason the principal will be told", 422)
    if to_status == "fulfilled" and req.kind == "grievance" and not (note or "").strip():
        raise DataRequestError("resolution_required", "Record how the grievance was resolved", 422)

    result: dict[str, Any] = {}
    action = AuditAction.data_request_update
    if to_status == "fulfilled":
        if req.patient_id is None:
            raise DataRequestError("record_purged", "The record has already been purged")
        patient = db.get(Patient, req.patient_id)
        if req.kind == "correction":
            req.linked_item_ids = _validate_corrections(db, req, list(corrected_item_ids or []))
            result["linked_item_ids"] = req.linked_item_ids
        elif req.kind == "erasure":
            outcome = restrict_patient(db, patient, legal_hold=legal_hold, actor=actor)
            result["erasure"] = {
                **outcome,
                "retention_until": outcome["retention_until"].isoformat(),
            }
            action = AuditAction.data_erasure

    previous = req.status
    req.status = to_status
    req.handled_by_user_id = actor.id
    if to_status in ("fulfilled", "rejected"):
        req.closed_at = _now()
        req.resolution = (note or "").strip() or None
    _event(db, req, actor, to_status, frm=previous, to=to_status, note=note)
    _audit(db, actor, action, req)
    db.commit()
    db.refresh(req)
    return result


def add_note(db: Session, req: DataRequest, actor: User, note: str) -> None:
    _event(db, req, actor, "note", note=note)
    _audit(db, actor, AuditAction.data_request_update, req)
    db.commit()


def events(db: Session, request_id: uuid.UUID) -> list[DataRequestEvent]:
    return list(
        db.execute(
            select(DataRequestEvent)
            .where(DataRequestEvent.request_id == request_id)
            .order_by(DataRequestEvent.at, DataRequestEvent.id)
        ).scalars()
    )


def is_overdue(req: DataRequest, *, at: datetime | None = None) -> bool:
    return req.status in ("received", "in_review") and (_aware(req.due_at) or _now()) < (at or _now())


# ---------------------------------------------------------------------------
# Access export (s.11): a summary the principal can read
# ---------------------------------------------------------------------------
def active_nomination(db: Session, patient_id: uuid.UUID) -> dict | None:
    row = db.execute(
        select(DataRequest)
        .where(
            DataRequest.patient_id == patient_id,
            DataRequest.kind == "nomination",
            DataRequest.status == "fulfilled",
        )
        .order_by(DataRequest.closed_at.desc())
        .limit(1)
    ).scalar_one_or_none()
    if row is None or not row.payload:
        return None
    nominee = row.payload.get("nominee") or {}
    return {
        "name": nominee.get("name"),
        "relationship": nominee.get("relationship"),
        "recorded_at": row.closed_at.isoformat() if row.closed_at else None,
    }


def build_export(db: Session, patient: Patient) -> dict[str, Any]:
    """Everything the hospital holds about the patient, in plain terms.

    Section 11 asks for a summary of the data and the processing, the
    identities of the fiduciaries and processors it was shared with, and a
    description of what was shared. Rejected extractions are left out (they
    are machine errors staff discarded); unverified ones are marked.
    """
    facility = db.get(Facility, patient.facility_id) if patient.facility_id else None
    documents = list(
        db.execute(
            select(Document).where(Document.patient_id == patient.id).order_by(Document.created_at)
        ).scalars()
    )
    items = list(
        db.execute(
            select(ClinicalItem)
            .where(
                ClinicalItem.patient_id == patient.id,
                ClinicalItem.review_status != ReviewStatus.rejected.value,
            )
            .order_by(ClinicalItem.kind, ClinicalItem.label, ClinicalItem.effective_date)
        ).scalars()
    )
    consents = list(
        db.execute(
            select(Consent).where(Consent.patient_id == patient.id).order_by(Consent.created_at)
        ).scalars()
    )
    visits = list(
        db.execute(
            select(Visit).where(Visit.patient_id == patient.id).order_by(Visit.checked_in_at)
        ).scalars()
    )
    summary = db.execute(
        select(Summary).where(Summary.patient_id == patient.id).order_by(Summary.created_at.desc()).limit(1)
    ).scalar_one_or_none()
    access_rows = list(
        db.execute(
            select(AuditLog.action, AuditLog.actor_role, AuditLog.created_at)
            .where(AuditLog.patient_id == patient.id)
            .order_by(AuditLog.created_at.desc())
            .limit(200)
        ).all()
    )

    def _iso(value: Any) -> str | None:
        return value.isoformat() if value is not None else None

    return {
        "generated_at": _now().isoformat(),
        "data_fiduciary": {
            "name": facility.name if facility else None,
            "grievance_officer": {
                "name": settings.grievance_officer_name,
                "email": settings.grievance_officer_email or None,
                "phone": settings.grievance_officer_phone or None,
            },
        },
        "summary": {
            "name": patient.full_name,
            "uhid": patient.uhid,
            "abha_id": patient.abha_id,
            "age": patient.age,
            "sex": patient.sex,
            "date_of_birth": _iso(patient.date_of_birth),
            "phone": patient.phone,
            "preferred_language": patient.preferred_language,
            "registered_at": _iso(patient.created_at),
            "documents": len(documents),
            "clinical_items": len(items),
            "visits": len(visits),
            "latest_summary_at": _iso(summary.created_at) if summary else None,
        },
        "processing": {
            "purposes": sorted({p for c in consents for p in (c.purposes or [])}),
            "processors": [
                "Hospital record system and its cloud hosting in India",
                "Google Cloud Vertex AI, India region (document reading, summaries)",
                "Sarvam AI (Indian-language reading, speech and translation)",
            ],
            "shared_with": [],
        },
        "consents": [
            {
                "status": c.status.value,
                "scope": c.scope.value,
                "purposes": c.purposes or [],
                "notice_version": c.notice_version,
                "notice_language": c.notice_language,
                "given_at": _iso(c.granted_at),
                "withdrawn_at": _iso(c.revoked_at),
            }
            for c in consents
        ],
        "documents": [
            {
                "id": str(d.id),
                "type": d.doc_type.value,
                "filename": d.filename,
                "uploaded_at": _iso(d.created_at),
                "status": d.status.value,
            }
            for d in documents
        ],
        "clinical_items": [
            {
                "kind": i.kind.value,
                "label": i.label,
                "value": i.value,
                "unit": i.unit,
                "date": _iso(i.effective_date),
                "checked_by_staff": bool(i.verified),
                "corrected": i.review_status == ReviewStatus.edited.value,
                "source_document_id": str(i.source_document_id),
            }
            for i in items
        ],
        "visits": [
            {"date": _iso(v.visit_date), "token": v.token_label, "status": v.status} for v in visits
        ],
        "access_history": [
            {"action": getattr(a, "value", a), "role": r, "at": _iso(t)} for a, r, t in access_rows
        ],
        "nomination": active_nomination(db, patient.id),
    }


def render_export_html(export: dict[str, Any]) -> str:
    """Printable page for the patient (A4). All values escaped."""
    e = html.escape

    def _v(value: Any) -> str:
        return e("" if value is None else str(value))

    s = export["summary"]
    rows = "".join(
        f"<tr><th scope='row'>{e(label)}</th><td>{_v(s.get(key))}</td></tr>"
        for label, key in (
            ("Name", "name"),
            ("UHID", "uhid"),
            ("ABHA number", "abha_id"),
            ("Age", "age"),
            ("Sex", "sex"),
            ("Phone", "phone"),
            ("Registered", "registered_at"),
        )
    )
    docs = "".join(
        f"<tr><td>{_v(d['uploaded_at'])[:10]}</td><td>{_v(d['type'])}</td><td>{_v(d['filename'])}</td></tr>"
        for d in export["documents"]
    ) or "<tr><td colspan='3'>None</td></tr>"
    items = "".join(
        f"<tr><td>{_v(i['kind'])}</td><td>{_v(i['label'])}</td>"
        f"<td>{_v(i['value'])} {_v(i['unit'])}</td><td>{_v(i['date'])}</td>"
        f"<td>{'Yes' if i['checked_by_staff'] else 'Not yet'}</td></tr>"
        for i in export["clinical_items"]
    ) or "<tr><td colspan='5'>None</td></tr>"
    consents = "".join(
        f"<li>{_v(c['status'])} ({_v(c['scope'])}), given {_v(c['given_at'])[:10]}"
        f"{', withdrawn ' + _v(c['withdrawn_at'])[:10] if c['withdrawn_at'] else ''}</li>"
        for c in export["consents"]
    ) or "<li>None recorded</li>"
    processors = "".join(f"<li>{e(p)}</li>" for p in export["processing"]["processors"])
    officer = export["data_fiduciary"]["grievance_officer"]
    contact = ", ".join(_v(x) for x in (officer["name"], officer["email"], officer["phone"]) if x)
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Your health record: copy for the patient</title>
<style>
@page {{ size: A4; margin: 14mm; }}
body {{ font-family: 'Noto Sans', system-ui, sans-serif; color: #1b1b1b; line-height: 1.4; max-width: 185mm; margin: 0 auto; }}
h1 {{ font-size: 1.3rem; }} h2 {{ font-size: 1.05rem; margin-top: 1.2rem; }}
table {{ border-collapse: collapse; width: 100%; font-size: .9rem; }}
th, td {{ border: 1px solid #999; padding: .25rem .4rem; text-align: left; vertical-align: top; }}
.meta {{ font-size: .85rem; color: #444; }}
</style>
</head>
<body>
<h1>Your health record at {_v(export['data_fiduciary']['name'])}</h1>
<p class="meta">Prepared {_v(export['generated_at'])[:16].replace('T', ' ')} UTC under section 11 of the
Digital Personal Data Protection Act, 2023. Questions: {contact}.</p>
<h2>About you</h2><table>{rows}</table>
<h2>Documents we hold ({len(export['documents'])})</h2>
<table><thead><tr><th>Date</th><th>Type</th><th>File</th></tr></thead><tbody>{docs}</tbody></table>
<h2>Clinical information read from your documents ({len(export['clinical_items'])})</h2>
<p class="meta">"Checked" means hospital staff compared it with the original document.</p>
<table><thead><tr><th>Kind</th><th>Item</th><th>Value</th><th>Date</th><th>Checked</th></tr></thead>
<tbody>{items}</tbody></table>
<h2>Your consent</h2><ul>{consents}</ul>
<h2>Who processes your data for the hospital</h2><ul>{processors}</ul>
<p class="meta">Your record has been opened {len(export['access_history'])} times (latest 200 shown in the
digital copy). Ask the grievance officer if you want the list.</p>
</body>
</html>"""
