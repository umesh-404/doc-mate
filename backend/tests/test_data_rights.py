"""Data-principal requests, erasure, retention, audit checkpoints, incidents.

Runs on SQLite by default and on Postgres with TEST_DATABASE_URL (then the
0008 triggers and the purge function are exercised too).
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from app.db.compliance_models import AuditCheckpoint, DataRequest, DataRequestEvent, Incident
from app.db.feedback_display_models import SummaryViewCache
from app.db.models import (
    AuditAction,
    AuditLog,
    Chunk,
    ClinicalItem,
    ClinicalItemKind,
    Consent,
    ConsentScope,
    ConsentStatus,
    Department,
    Document,
    DocumentStatus,
    DocumentType,
    Facility,
    Patient,
    Summary,
    Visit,
)
from app.governance import data_rights, retention
from app.governance.audit import _chain_tail, record_access, verify_chain
from app.governance.audit_chain import compute_row_hash, verify_rows
from tests.conftest import bearer_for, default_facility, requires_postgres

NOW = datetime.now(timezone.utc)


# ---------------------------------------------------------------------------
# Builders
# ---------------------------------------------------------------------------
@pytest.fixture()
def staff(make_user):
    return {
        "reception": make_user("reception"),
        "doctor": make_user("doctor"),
        "admin": make_user("admin", mfa_enabled=True),
    }


def H(user):
    return bearer_for(user)


def make_patient(db, *, name="Lakshmi Devi", facility=None, created_days_ago=0):
    patient = Patient(
        id=uuid.uuid4(),
        full_name=name,
        age=41,
        sex="female",
        phone="9000000001",
        uhid=f"U{uuid.uuid4().hex[:6]}",
        facility_id=(facility or default_facility(db)).id,
    )
    db.add(patient)
    db.commit()
    if created_days_ago:
        patient.created_at = NOW - timedelta(days=created_days_ago)
        db.commit()
    return patient


def make_record(db, patient, *, days_ago=0):
    """A document with an item, a chunk, a summary (+cache), a waiting visit
    and an active consent."""
    at = NOW - timedelta(days=days_ago)
    doc = Document(
        id=uuid.uuid4(),
        patient_id=patient.id,
        doc_type=DocumentType.lab_report,
        status=DocumentStatus.extracted,
        filename="hba1c.png",
        storage_key=f"patients/{patient.id}/{uuid.uuid4().hex}.png",
        extracted_text="HbA1c 8.1 %",
    )
    db.add(doc)
    db.flush()
    item = ClinicalItem(
        id=uuid.uuid4(),
        patient_id=patient.id,
        source_document_id=doc.id,
        kind=ClinicalItemKind.observation,
        label="HbA1c",
        value="8.1",
        unit="%",
        effective_date=at.date(),
    )
    chunk = Chunk(id=uuid.uuid4(), patient_id=patient.id, document_id=doc.id, text="HbA1c 8.1 %")
    summary = Summary(id=uuid.uuid4(), patient_id=patient.id, language="en", sections={"x": []})
    db.add_all([item, chunk, summary])
    db.flush()
    db.add(SummaryViewCache(summary_id=summary.id, language="hi", mode="translated", payload={"stub": True}))
    db.add(
        Consent(
            patient_id=patient.id,
            scope=ConsentScope.full_record,
            status=ConsentStatus.granted,
            granted_at=at,
        )
    )
    dept = db.execute(
        select(Department).where(Department.facility_id == patient.facility_id, Department.code == "MED")
    ).scalar_one_or_none()
    if dept is None:
        dept = Department(id=uuid.uuid4(), facility_id=patient.facility_id, name="Medicine", code="MED")
        db.add(dept)
        db.flush()
    token = len(db.execute(select(Visit.id).where(Visit.department_id == dept.id)).all()) + 1
    db.add(
        Visit(
            id=uuid.uuid4(),
            patient_id=patient.id,
            facility_id=patient.facility_id,
            department_id=dept.id,
            visit_date=at.date(),
            token_number=token,
            token_label=f"MED-{token}",
            status="waiting",
            checked_in_at=at,
        )
    )
    db.commit()
    return doc, item


def log_request(client, staff, patient, kind="access", **extra):
    body = {"kind": kind, "verification_method": "photo_id_in_person", **extra}
    resp = client.post(f"/patients/{patient.id}/data-requests", json=body, headers=H(staff["reception"]))
    assert resp.status_code == 201, resp.text
    return resp.json()


def move(client, staff, request_id, to_status, **extra):
    return client.post(
        f"/data-requests/{request_id}/transition",
        json={"to_status": to_status, **extra},
        headers=H(staff["admin"]),
    )


def fulfil(client, staff, request_id, **extra):
    assert move(client, staff, request_id, "in_review").status_code == 200
    resp = move(client, staff, request_id, "fulfilled", **extra)
    assert resp.status_code == 200, resp.text
    return resp.json()


def utc(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def years_from_today(years: int) -> str:
    today = date.today()
    try:
        return today.replace(year=today.year + years).isoformat()
    except ValueError:
        return today.replace(year=today.year + years, day=28).isoformat()


# ---------------------------------------------------------------------------
# Due dates
# ---------------------------------------------------------------------------
def test_grievance_due_date_uses_the_rule_14_outer_limit(monkeypatch):
    from app.core.config import settings

    received = datetime(2027, 6, 1, 9, 0, tzinfo=timezone.utc)
    due, basis = data_rights.compute_due("grievance", received)
    assert due == received + timedelta(days=90) and basis == "dpdp_rule_14_3"
    monkeypatch.setattr(settings, "grievance_due_days", 400)
    assert data_rights.compute_due("grievance", received)[0] == received + timedelta(days=90)
    monkeypatch.setattr(settings, "grievance_due_days", 15)
    assert data_rights.compute_due("grievance", received)[0] == received + timedelta(days=15)


@pytest.mark.parametrize("kind", ["access", "correction", "erasure", "nomination"])
def test_other_requests_use_the_configured_window(kind, monkeypatch):
    from app.core.config import settings

    received = datetime(2027, 6, 1, tzinfo=timezone.utc)
    assert data_rights.compute_due(kind, received) == (received + timedelta(days=30), "hospital_policy")
    monkeypatch.setattr(settings, "data_request_due_days", 7)
    assert data_rights.compute_due(kind, received)[0] == received + timedelta(days=7)
    monkeypatch.setattr(settings, "data_request_due_days", 1000)
    assert data_rights.compute_due(kind, received)[0] == received + timedelta(days=90)


def test_created_request_carries_due_date_and_overdue_flag(client, db, staff):
    patient = make_patient(db)
    received = (NOW - timedelta(days=100)).isoformat()
    body = log_request(client, staff, patient, "grievance", received_at=received, details="Long wait")
    assert body["due_basis"] == "dpdp_rule_14_3"
    assert body["overdue"] is True
    listed = client.get("/data-requests?overdue=true", headers=H(staff["admin"])).json()
    assert [r["id"] for r in listed["items"]] == [body["id"]]


def test_future_received_at_is_refused(client, db, staff):
    patient = make_patient(db)
    resp = client.post(
        f"/patients/{patient.id}/data-requests",
        json={
            "kind": "access",
            "verification_method": "abha_otp",
            "received_at": (NOW + timedelta(days=2)).isoformat(),
        },
        headers=H(staff["reception"]),
    )
    assert resp.status_code == 422


# ---------------------------------------------------------------------------
# Roles, lifecycle, audit trail
# ---------------------------------------------------------------------------
def test_role_matrix_for_the_request_workflow(client, db, staff):
    patient = make_patient(db)
    body = {"kind": "access", "verification_method": "photo_id_in_person"}
    url = f"/patients/{patient.id}/data-requests"
    denied = client.post(url, json=body, headers=H(staff["doctor"]))
    assert denied.status_code == 403 and denied.json()["detail"]["code"] == "insufficient_role"
    created = client.post(url, json=body, headers=H(staff["reception"]))
    assert created.status_code == 201
    rid = created.json()["id"]
    # Reception logs, but only the grievance officer decides.
    for role in ("reception", "doctor"):
        resp = client.post(
            f"/data-requests/{rid}/transition", json={"to_status": "in_review"}, headers=H(staff[role])
        )
        assert resp.status_code == 403
    assert move(client, staff, rid, "in_review").status_code == 200
    assert client.get(f"/data-requests/{rid}", headers=H(staff["reception"])).status_code == 200
    assert client.get(f"/data-requests/{rid}", headers=H(staff["doctor"])).status_code == 403


def test_nomination_needs_a_nominee_and_proxy_needs_a_name(client, db, staff):
    patient = make_patient(db)
    url = f"/patients/{patient.id}/data-requests"
    resp = client.post(
        url, json={"kind": "nomination", "verification_method": "abha_otp"}, headers=H(staff["reception"])
    )
    assert resp.status_code == 422
    resp = client.post(
        url,
        json={"kind": "access", "verification_method": "guardian_with_id", "requester_relationship": "parent"},
        headers=H(staff["reception"]),
    )
    assert resp.status_code == 422
    created = log_request(
        client,
        staff,
        patient,
        "nomination",
        nominee={"name": "Ravi Kumar", "relationship": "son", "contact": "9000000002"},
    )
    fulfil(client, staff, created["id"])
    assert data_rights.active_nomination(db, patient.id)["name"] == "Ravi Kumar"


def test_lifecycle_rules_and_event_trail(client, db, staff, audit_start):
    patient = make_patient(db)
    rid = log_request(client, staff, patient, "grievance")["id"]
    # Cannot jump from received to fulfilled.
    assert move(client, staff, rid, "fulfilled", note="x").status_code == 409
    assert move(client, staff, rid, "in_review").status_code == 200
    # Grievance resolution and rejection reasons are mandatory.
    assert move(client, staff, rid, "fulfilled").status_code == 422
    assert move(client, staff, rid, "rejected").status_code == 422
    done = move(client, staff, rid, "fulfilled", note="Apologised; queue display fixed")
    assert done.status_code == 200
    assert done.json()["request"]["status"] == "fulfilled"
    # Closed requests are final.
    assert move(client, staff, rid, "rejected", note="late").status_code == 409

    detail = client.get(f"/data-requests/{rid}", headers=H(staff["admin"])).json()
    assert [e["event"] for e in detail["events"]] == ["created", "in_review", "fulfilled"]
    assert detail["events"][-1]["actor_role"] == "admin"
    assert detail["resolution"].startswith("Apologised")

    rows = db.execute(
        select(AuditLog.action, AuditLog.patient_id, AuditLog.outcome).where(AuditLog.seq > audit_start)
    ).all()
    actions = [a for a, _, _ in rows]
    assert AuditAction.data_request_create in actions
    assert AuditAction.data_request_update in actions
    assert all(p == patient.id for a, p, _ in rows if a == AuditAction.data_request_update)
    # Refused transitions are on record too, with their status.
    assert {o for a, _, o in rows if a == AuditAction.data_request_update} >= {200, 409, 422}


def test_rejection_with_reason(client, db, staff):
    patient = make_patient(db)
    rid = log_request(client, staff, patient, "erasure")["id"]
    resp = move(client, staff, rid, "rejected", note="Identity could not be verified")
    assert resp.status_code == 200
    assert resp.json()["request"]["status"] == "rejected"
    db.expire_all()
    assert db.get(Patient, patient.id).restricted_at is None


# ---------------------------------------------------------------------------
# Scope
# ---------------------------------------------------------------------------
def test_requests_are_facility_scoped(client, db, staff):
    other = Facility(id=uuid.uuid4(), name="Other Hospital", code="OTH")
    db.add(other)
    db.commit()
    stranger = make_patient(db, facility=other, name="Other Patient")
    url = f"/patients/{stranger.id}/data-requests"
    body = {"kind": "access", "verification_method": "photo_id_in_person"}
    assert client.post(url, json=body, headers=H(staff["reception"])).status_code == 404
    assert client.get(url, headers=H(staff["reception"])).status_code == 404

    # A request at the other facility is invisible to this facility's admin.
    foreign = DataRequest(
        id=uuid.uuid4(),
        patient_id=stranger.id,
        patient_ref=stranger.id,
        facility_id=other.id,
        kind="access",
        status="received",
        requester_relationship="self",
        verification_method="abha_otp",
        received_at=NOW,
        due_at=NOW + timedelta(days=30),
        due_basis="hospital_policy",
    )
    db.add(foreign)
    db.commit()
    assert client.get(f"/data-requests/{foreign.id}", headers=H(staff["admin"])).status_code == 404
    assert move(client, staff, foreign.id, "in_review").status_code == 404
    assert client.get(f"/data-requests/{foreign.id}/export", headers=H(staff["admin"])).status_code == 404
    listed = client.get("/data-requests", headers=H(staff["admin"])).json()
    assert str(foreign.id) not in {r["id"] for r in listed["items"]}


# ---------------------------------------------------------------------------
# Access export
# ---------------------------------------------------------------------------
def test_access_export_json_and_html(client, db, staff, audit_start):
    patient = make_patient(db, name="<script>alert(1)</script> Devi")
    doc, item = make_record(db, patient)
    rid = log_request(client, staff, patient, "access")["id"]
    assert client.get(f"/data-requests/{rid}/export", headers=H(staff["admin"])).status_code == 409
    fulfil(client, staff, rid)

    export = client.get(f"/data-requests/{rid}/export", headers=H(staff["reception"]))
    assert export.status_code == 200
    data = export.json()
    assert data["summary"]["name"].endswith("Devi")
    assert [d["id"] for d in data["documents"]] == [str(doc.id)]
    assert data["clinical_items"][0]["label"] == "HbA1c"
    assert data["clinical_items"][0]["checked_by_staff"] is False
    assert data["consents"] and data["processing"]["processors"]

    page = client.get(f"/data-requests/{rid}/export.html", headers=H(staff["admin"]))
    assert page.status_code == 200
    assert page.headers["content-type"].startswith("text/html")
    assert "no-store" in page.headers["cache-control"]
    assert "<script>alert(1)</script>" not in page.text
    assert "&lt;script&gt;" in page.text
    assert client.get(f"/data-requests/{rid}/export", headers=H(staff["doctor"])).status_code == 403

    exports = db.execute(
        select(AuditLog).where(AuditLog.seq > audit_start, AuditLog.action == AuditAction.data_export)
    ).scalars().all()
    ok = [e for e in exports if e.outcome == 200]
    assert len(ok) == 2 and all(e.patient_id == patient.id for e in ok)


def test_rejected_items_are_not_exported(client, db, staff):
    patient = make_patient(db)
    _, item = make_record(db, patient)
    item.review_status = "rejected"
    db.commit()
    rid = log_request(client, staff, patient, "access")["id"]
    fulfil(client, staff, rid)
    data = client.get(f"/data-requests/{rid}/export", headers=H(staff["admin"])).json()
    assert data["clinical_items"] == []


# ---------------------------------------------------------------------------
# Correction (links to the clinical-item edit flow)
# ---------------------------------------------------------------------------
def test_correction_links_to_edited_items_with_provenance(client, db, staff):
    patient = make_patient(db)
    _, item = make_record(db, patient)
    rid = log_request(
        client,
        staff,
        patient,
        "correction",
        corrections=[{"item_id": str(item.id), "field": "value", "requested_value": "7.1"}],
    )["id"]
    assert move(client, staff, rid, "in_review").status_code == 200
    # Not corrected yet.
    resp = move(client, staff, rid, "fulfilled", corrected_item_ids=[str(item.id)])
    assert resp.status_code == 409 and resp.json()["detail"]["code"] == "item_not_corrected"
    # Without naming items.
    assert move(client, staff, rid, "fulfilled").status_code == 422

    edited = client.patch(
        f"/clinical-items/{item.id}",
        json={"value": "7.1", "reason": "patient correction"},
        headers=H(staff["doctor"]),
    )
    assert edited.status_code == 200, edited.text
    resp = move(client, staff, rid, "fulfilled", corrected_item_ids=[str(item.id)])
    assert resp.status_code == 200, resp.text
    assert resp.json()["request"]["linked_item_ids"] == [str(item.id)]
    db.expire_all()
    fresh = db.get(ClinicalItem, item.id)
    assert fresh.original_values["value"] == "8.1" and fresh.verified_by_user_id == staff["doctor"].id

    # Items of another patient are refused.
    other = make_patient(db, name="Someone Else")
    _, foreign_item = make_record(db, other)
    rid2 = log_request(client, staff, patient, "correction")["id"]
    move(client, staff, rid2, "in_review")
    resp = move(client, staff, rid2, "fulfilled", corrected_item_ids=[str(foreign_item.id)])
    assert resp.status_code == 404


# ---------------------------------------------------------------------------
# Erasure
# ---------------------------------------------------------------------------
def test_erasure_restricts_record_and_purges_derived_data(client, db, staff, audit_start):
    patient = make_patient(db)
    doc, item = make_record(db, patient)
    rid = log_request(client, staff, patient, "erasure")["id"]
    result = fulfil(client, staff, rid)["result"]["erasure"]
    assert result["derived_purged"]["chunks"] == 1
    assert result["derived_purged"]["summaries"] == 1
    assert result["visits_cancelled"] == 1 and result["consents_withdrawn"] == 1
    assert result["retention_until"] == years_from_today(3)

    db.expire_all()
    fresh = db.get(Patient, patient.id)
    assert fresh.restricted_at is not None and fresh.restriction_reason == "erasure_request"
    # Derived data is gone; the medical record itself is kept for retention.
    assert db.execute(select(Chunk).where(Chunk.patient_id == patient.id)).first() is None
    assert db.execute(select(Summary).where(Summary.patient_id == patient.id)).first() is None
    assert db.execute(select(SummaryViewCache)).first() is None
    assert db.get(Document, doc.id).extracted_text is None
    assert db.get(ClinicalItem, item.id) is not None
    assert db.execute(select(Visit.status).where(Visit.patient_id == patient.id)).scalar() == "cancelled"
    assert (
        db.execute(select(Consent.status).where(Consent.patient_id == patient.id)).scalar()
        == ConsentStatus.revoked
    )
    assert AuditAction.data_erasure in db.execute(
        select(AuditLog.action).where(AuditLog.seq > audit_start)
    ).scalars().all()


CLINICAL_VIEWS = (
    "/patients/{pid}",
    "/patients/{pid}/summary",
    "/patients/{pid}/observations",
    "/patients/{pid}/consent",
    "/patients/{pid}/audit",
    "/patients/{pid}/interactions",
    "/patients/{pid}/codes",
    "/patients/{pid}/fhir",
    "/patients/{pid}/triage",
    "/patients/{pid}/consult",
    "/documents?patient_id={pid}",
)


def test_erasure_blocks_every_clinical_view(client, db, staff):
    patient = make_patient(db)
    doc, item = make_record(db, patient)
    for role in ("reception", "doctor"):
        assert client.get(f"/patients/{patient.id}", headers=H(staff[role])).status_code == 200
    rid = log_request(client, staff, patient, "erasure")["id"]
    fulfil(client, staff, rid)

    for template in CLINICAL_VIEWS:
        url = template.format(pid=patient.id)
        for role in ("reception", "doctor"):
            resp = client.get(url, headers=H(staff[role]))
            assert resp.status_code in (403, 404), f"{role} {url} -> {resp.status_code}"
            assert patient.full_name not in resp.text
    for url in (f"/documents/{doc.id}", f"/documents/{doc.id}/file"):
        assert client.get(url, headers=H(staff["doctor"])).status_code == 404
    assert client.patch(
        f"/clinical-items/{item.id}", json={"value": "1", "reason": "typo fix"}, headers=H(staff["doctor"])
    ).status_code == 404
    listed = client.get("/patients", headers=H(staff["reception"]))
    assert listed.status_code == 200
    assert str(patient.id) not in {p["id"] for p in listed.json()}
    found = client.get(f"/patients?q={patient.uhid}", headers=H(staff["reception"]))
    assert found.json() == []
    # The data-rights trail stays reachable: a grievance about the erasure.
    assert client.get(f"/patients/{patient.id}/data-requests", headers=H(staff["reception"])).status_code == 200
    log_request(client, staff, patient, "grievance", details="Was my record removed?")


def test_erasure_with_legal_hold(client, db, staff):
    patient = make_patient(db)
    rid = log_request(client, staff, patient, "erasure")["id"]
    fulfil(client, staff, rid, legal_hold=True)
    db.expire_all()
    assert db.get(Patient, patient.id).legal_hold is True


# ---------------------------------------------------------------------------
# Retention job
# ---------------------------------------------------------------------------
class FakeStorage:
    def __init__(self, fail_on: str | None = None) -> None:
        self.deleted: list[str] = []
        self.put: dict[str, bytes] = {}
        self.fail_on = fail_on

    def delete(self, key: str) -> None:
        if self.fail_on and self.fail_on in key:
            raise RuntimeError("storage down")
        self.deleted.append(key)

    def put_object(self, key: str, body: bytes, content_type=None) -> None:
        self.put[key] = body


def run(db, storage=None, **kw):
    storage = storage or FakeStorage()
    return retention.run_retention(db, delete_object=storage.delete, put_object=storage.put_object, **kw)


def _restricted_past_retention(client, db, staff, **kw):
    patient = make_patient(db, **kw)
    doc, _ = make_record(db, patient)
    rid = log_request(client, staff, patient, "erasure", requester_name="Lakshmi")["id"]
    fulfil(client, staff, rid)
    db.expire_all()
    fresh = db.get(Patient, patient.id)
    fresh.retention_until = date.today() - timedelta(days=1)
    db.commit()
    return fresh, doc, rid


def test_retention_job_hard_purges_expired_records_and_files(client, db, staff):
    patient, doc, rid = _restricted_past_retention(client, db, staff)
    key = doc.storage_key
    keep = make_patient(db, name="Still In Retention")
    fulfil(client, staff, log_request(client, staff, keep, "erasure")["id"])
    storage = FakeStorage()

    preview = run(db, storage, dry_run=True)
    assert preview["patients_due"] == 1 and storage.deleted == []

    report = run(db, storage)
    assert report["patients_purged"] == 1 and report["files_deleted"] == 1
    assert storage.deleted == [key]
    db.expire_all()
    assert db.get(Patient, patient.id) is None
    assert db.get(Patient, keep.id) is not None
    for model in (Document, ClinicalItem, Chunk, Visit, Consent):
        assert db.execute(select(model).where(model.patient_id == patient.id)).first() is None
    # The request survives as evidence, without identity.
    req = db.get(DataRequest, uuid.UUID(rid))
    assert req.patient_id is None and req.patient_ref == patient.id
    assert req.requester_name is None and req.status == "fulfilled"
    assert db.execute(select(DataRequestEvent).where(DataRequestEvent.request_id == req.id)).first()
    purge_rows = db.execute(
        select(AuditLog).where(AuditLog.action == AuditAction.retention_purge, AuditLog.patient_id == patient.id)
    ).scalars().all()
    assert len(purge_rows) == 1
    # A second run finds nothing.
    assert run(db)["patients_due"] == 0


def test_legal_hold_and_storage_failure_block_the_purge(client, db, staff):
    held, _, _ = _restricted_past_retention(client, db, staff, name="Held")
    held.legal_hold = True
    db.commit()
    failing, doc, _ = _restricted_past_retention(client, db, staff, name="Failing")
    doc_id = doc.id
    report = run(db, FakeStorage(fail_on=str(failing.id)))
    assert report["patients_due"] == 1 and report["patients_failed"] == 1
    db.expire_all()
    assert db.get(Patient, held.id) is not None
    assert db.get(Patient, failing.id) is not None
    assert db.get(Document, doc_id) is not None


def test_inactive_records_are_purged_only_when_enabled(client, db, staff, monkeypatch):
    from app.core.config import settings

    old = make_patient(db, name="Old Inactive", created_days_ago=4 * 365)
    recent = make_patient(db, name="Seen Last Month", created_days_ago=30)
    assert run(db)["patients_purged"] == 0
    monkeypatch.setattr(settings, "retention_purge_inactive", True)
    assert run(db)["patients_purged"] >= 1
    db.expire_all()
    assert db.get(Patient, old.id) is None
    assert db.get(Patient, recent.id) is not None


def test_retention_overview_and_run_endpoints(client, db, staff):
    resp = client.get("/admin/retention", headers=H(staff["admin"]))
    assert resp.status_code == 200
    classes = {p["record_class"]: p for p in resp.json()["policy"]}
    assert classes["audit_log"]["days"] >= 365
    assert classes["application_logs"]["days"] >= 180
    assert set(classes) >= {"opd_record", "documents", "audit_log", "application_logs", "backups"}
    assert client.get("/admin/retention", headers=H(staff["doctor"])).status_code == 403
    out = client.post("/admin/retention/run", json={}, headers=H(staff["admin"]))
    assert out.status_code == 200 and out.json()["dry_run"] is True


def test_audit_floor_cannot_be_configured_below_a_year(monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "retention_audit_days", 30)
    assert retention.audit_retention_days() == 365


def test_periodic_retention_task_is_registered():
    from app.workers import tasks
    from app.workers.queue_app import queue_app

    assert tasks.RETENTION_TASK in queue_app.tasks
    periodic = {p.periodic_id for p in queue_app.periodic_registry.periodic_tasks.values()}
    assert "retention" in periodic


# ---------------------------------------------------------------------------
# Audit purge with checkpoints
# ---------------------------------------------------------------------------
def append_backdated(db, n: int, days_ago: int) -> list[int]:
    at = NOW - timedelta(days=days_ago)
    seqs = []
    for _ in range(n):
        seq, prev = _chain_tail(db)
        row = AuditLog(
            id=uuid.uuid4(),
            seq=seq + 1,
            created_at=at,
            updated_at=at,
            action=AuditAction.view_patient,
            actor_role="doctor",
            break_glass=False,
            outcome=200,
            prev_hash=prev,
        )
        row.row_hash = compute_row_hash(prev, row)
        db.add(row)
        db.flush()
        seqs.append(row.seq)
    db.commit()
    return seqs


def _fresh_row(db):
    record_access(db, action=AuditAction.view_retention, resource_type="retention")
    db.commit()


def test_audit_purge_keeps_the_chain_verifiable(db):
    assert verify_chain(db)["ok"]
    old = append_backdated(db, 5, days_ago=2000)
    _fresh_row(db)
    storage = FakeStorage()
    report = run(db, storage)
    assert report["audit_rows_purged"] >= 5
    remaining = set(db.execute(select(AuditLog.seq).where(AuditLog.seq.in_(old))).scalars())
    assert remaining == set()

    cp = db.execute(select(AuditCheckpoint).where(AuditCheckpoint.through_seq == old[-1])).scalar_one()
    assert cp.from_seq <= old[0] and cp.row_count == cp.through_seq - cp.from_seq + 1
    assert cp.archive_key in storage.put
    archived = storage.put[cp.archive_key].decode().strip().splitlines()
    assert len(archived) == cp.row_count

    result = verify_chain(db)
    assert result["ok"], result
    assert result["checkpoints_bridged"] >= 1
    purge_row = db.execute(
        select(AuditLog).where(AuditLog.action == AuditAction.audit_purge).order_by(AuditLog.seq.desc())
    ).scalars().first()
    assert purge_row.details["through_seq"] == old[-1]
    assert purge_row.details["count"] == cp.row_count


def test_young_rows_and_the_head_are_never_purged(db):
    young = append_backdated(db, 2, days_ago=200)  # past CERT-In's 180 days, inside the floor
    head = append_backdated(db, 1, days_ago=3000)  # old, but the newest row
    report = run(db)
    assert report["audit_rows_purged"] == 0
    assert db.execute(select(AuditLog).where(AuditLog.seq == head[0])).first() is not None
    with pytest.raises(RuntimeError):
        retention.purge_audit_range(db, young[0], young[1])
    db.rollback()
    assert verify_chain(db)["ok"]


def _chain(n: int) -> list[dict]:
    rows = []
    prev = "0" * 64
    for seq in range(1, n + 1):
        row = {
            "seq": seq, "id": str(uuid.uuid4()), "created_at": NOW, "actor_user_id": None,
            "actor_role": None, "action": "view_patient", "resource_type": None, "resource_id": None,
            "patient_id": None, "break_glass": False, "reason": None, "outcome": 200, "request_id": None,
            "client_ip": None, "user_agent": None, "details": None, "prev_hash": prev,
        }
        row["row_hash"] = compute_row_hash(prev, row)
        prev = row["row_hash"]
        rows.append(row)
    return rows


def test_verifier_bridges_only_genuine_checkpoints():
    rows = _chain(6)
    good = {"from_seq": 1, "through_seq": 3, "anchor_before": "0" * 64, "anchor_after": rows[2]["row_hash"]}
    assert verify_rows(rows[3:], [good])["ok"]
    assert verify_rows(rows[3:], [])["problem"] == "chain_does_not_start_at_1"
    assert verify_rows(rows[3:], [{**good, "anchor_after": "f" * 64}])["problem"] == "prev_hash_mismatch"
    assert verify_rows(rows[3:], [{**good, "anchor_before": "e" * 64}])["problem"] == "checkpoint_anchor_mismatch"
    # Two adjacent purges chain into each other.
    first = {"from_seq": 1, "through_seq": 2, "anchor_before": "0" * 64, "anchor_after": rows[1]["row_hash"]}
    second = {"from_seq": 3, "through_seq": 3, "anchor_before": rows[1]["row_hash"], "anchor_after": rows[2]["row_hash"]}
    assert verify_rows(rows[3:], [first, second])["checkpoints_bridged"] == 2
    # A middle gap with no checkpoint, and an edited surviving row.
    assert verify_rows([rows[0], rows[1], rows[4]], [])["problem"] == "sequence_gap"
    tampered = [dict(rows[3], outcome=500), *rows[4:]]
    assert verify_rows(tampered, [good])["problem"] == "row_hash_mismatch"


@requires_postgres
def test_postgres_refuses_audit_deletes_outside_the_purge_function(db):
    recent = append_backdated(db, 1, days_ago=0)[0]
    _fresh_row(db)
    with pytest.raises(DBAPIError):
        db.execute(text("DELETE FROM audit_logs WHERE seq = :s"), {"s": recent})
    db.rollback()
    with pytest.raises(DBAPIError):
        db.execute(text("SET LOCAL docmate.audit_purge = 'on'"))
        db.execute(text("DELETE FROM audit_logs WHERE seq = :s"), {"s": recent})
    db.rollback()
    with pytest.raises(DBAPIError):
        db.execute(text("SELECT audit_logs_purge_range(:s, :s)"), {"s": recent})
    db.rollback()

    def checkpoint(before: str, after: str) -> AuditCheckpoint:
        return AuditCheckpoint(
            id=uuid.uuid4(), from_seq=recent, through_seq=recent, anchor_before=before,
            anchor_after=after, row_count=1, digest="c" * 64, prev_checkpoint_hash="0" * 64,
            checkpoint_hash="d" * 64,
        )

    # A checkpoint whose anchors do not match the live rows is refused.
    with pytest.raises(DBAPIError):
        db.add(checkpoint("a" * 64, "b" * 64))
        db.flush()
    db.rollback()
    # Even with a valid checkpoint, a row younger than a year cannot go.
    row = db.execute(select(AuditLog).where(AuditLog.seq == recent)).scalar_one()
    db.add(checkpoint(row.prev_hash, row.row_hash))
    db.flush()
    with pytest.raises(DBAPIError):
        db.execute(text("SELECT audit_logs_purge_range(:s, :s)"), {"s": recent})
    db.rollback()
    # Checkpoints themselves are append-only.
    with pytest.raises(DBAPIError):
        db.execute(text("DELETE FROM audit_checkpoints"))
    db.rollback()
    assert db.execute(select(AuditLog).where(AuditLog.seq == recent)).first() is not None
    assert verify_chain(db)["ok"]


# ---------------------------------------------------------------------------
# Incidents
# ---------------------------------------------------------------------------
def test_incident_clocks_and_notifications_due(client, db, staff):
    detected = NOW - timedelta(hours=8)
    resp = client.post(
        "/incidents",
        json={
            "title": "Lost laptop with exported reports",
            "category": "data_leak",
            "severity": "high",
            "detected_at": detected.isoformat(),
            "personal_data_breach": True,
            "affected_principals_estimate": 40,
        },
        headers=H(staff["admin"]),
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    iid = body["id"]
    cert_due = utc(body["cert_in_due_at"])
    board_due = utc(body["board_report_due_at"])
    assert abs((cert_due - detected).total_seconds() - 6 * 3600) < 2
    assert abs((board_due - detected).total_seconds() - 72 * 3600) < 2

    due = client.get("/incidents/notifications-due", headers=H(staff["admin"])).json()
    mine = {d["obligation"]: d for d in due if d["incident_id"] == iid}
    assert set(mine) == {"cert_in_report", "board_intimation", "board_detailed_report", "principal_notification"}
    assert mine["cert_in_report"]["overdue"] is True
    assert mine["board_detailed_report"]["overdue"] is False

    patched = client.patch(
        f"/incidents/{iid}",
        json={
            "cert_in_reported_at": NOW.isoformat(),
            "cert_in_reference": "CERTIN-123",
            "board_intimated_at": NOW.isoformat(),
            "note": "Reported by email and form",
        },
        headers=H(staff["admin"]),
    )
    assert patched.status_code == 200, patched.text
    obligations = {o["obligation"]: o for o in patched.json()["obligations"]}
    assert obligations["cert_in_report"]["done"] and obligations["cert_in_report"]["late"]
    due = client.get("/incidents/notifications-due", headers=H(staff["admin"])).json()
    assert {d["obligation"] for d in due if d["incident_id"] == iid} == {
        "board_detailed_report",
        "principal_notification",
    }
    closed = client.patch(f"/incidents/{iid}", json={"status": "closed"}, headers=H(staff["admin"]))
    assert closed.json()["closed_at"] and closed.json()["contained_at"]
    due = client.get("/incidents/notifications-due", headers=H(staff["admin"])).json()
    assert all(d["incident_id"] != iid for d in due)
    events = client.get(f"/incidents/{iid}", headers=H(staff["admin"])).json()["events"]
    assert events[0]["event"] == "created" and len(events) == 3


def test_incident_validation_roles_and_scope(client, db, staff):
    base = {"title": "Phishing mail", "category": "identity_theft_phishing"}
    assert client.post("/incidents", json=base, headers=H(staff["doctor"])).status_code == 403
    assert client.post("/incidents", json=base, headers=H(staff["reception"])).status_code == 403
    assert client.post("/incidents", json={**base, "category": "aliens"}, headers=H(staff["admin"])).status_code == 422
    future = {**base, "detected_at": (NOW + timedelta(days=1)).isoformat()}
    assert client.post("/incidents", json=future, headers=H(staff["admin"])).status_code == 422
    created = client.post("/incidents", json=base, headers=H(staff["admin"])).json()
    # Not a personal-data breach: only the CERT-In obligation.
    assert [o["obligation"] for o in created["obligations"]] == ["cert_in_report"]
    meta = client.get("/incidents/meta", headers=H(staff["admin"])).json()
    assert meta["cert_in_hours"] == 6 and "data_breach" in meta["categories"]
    assert db.get(Incident, uuid.UUID(created["id"])).reported_by_user_id == staff["admin"].id

    other = Facility(id=uuid.uuid4(), name="Other Hospital", code="OTH2")
    db.add(other)
    db.commit()
    assert client.post(
        "/incidents", json={**base, "facility_id": str(other.id)}, headers=H(staff["admin"])
    ).status_code == 404
    foreign = Incident(
        id=uuid.uuid4(), facility_id=other.id, title="Elsewhere", category="other", severity="low",
        status="open", detected_at=NOW, cert_in_due_at=NOW + timedelta(hours=6), personal_data_breach=False,
    )
    db.add(foreign)
    db.commit()
    assert client.get(f"/incidents/{foreign.id}", headers=H(staff["admin"])).status_code == 404
    listed = client.get("/incidents", headers=H(staff["admin"])).json()
    assert str(foreign.id) not in {i["id"] for i in listed}


# ---------------------------------------------------------------------------
# Consent notice
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("lang", ["en", "hi", "ta", "te"])
def test_consent_notice_in_four_languages(client, staff, lang):
    resp = client.get(f"/consent/notice?lang={lang}", headers=H(staff["reception"]))
    assert resp.status_code == 200
    body = resp.json()
    assert body["language"] == lang
    assert body["review_status"] == ("approved_reference" if lang == "en" else "needs_professional_review")
    content = body["content"]
    assert len(content["data_items"]) >= 5
    assert [p["code"] for p in content["purposes"]] == [
        "opd_care", "record_digitisation", "continuity_of_care", "abdm_linking", "quality_review",
    ]
    for key in ("withdraw", "rights", "grievance", "board"):
        assert content[key]
    assert "dpbi.gov.in" in content["board"]
    page = client.get(f"/consent/notice.html?lang={lang}", headers=H(staff["admin"]))
    assert page.status_code == 200 and f'lang="{lang}"' in page.text
    if lang != "en":
        assert "professional review" in page.text


def test_unknown_notice_language_is_refused(client, staff):
    assert client.get("/consent/notice?lang=fr", headers=H(staff["reception"])).status_code == 422


def test_consent_records_notice_and_desk_can_withdraw(client, db, staff):
    patient = make_patient(db)
    resp = client.post(
        f"/patients/{patient.id}/consent",
        json={
            "scope": "full_record",
            "notice_language": "ta",
            "purposes": ["opd_care", "record_digitisation"],
            "consenting_party": "guardian",
        },
        headers=H(staff["doctor"]),
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["notice_language"] == "ta" and body["notice_version"]
    assert body["purposes"] == ["opd_care", "record_digitisation"]
    assert body["consenting_party"] == "guardian"
    bad = client.post(
        f"/patients/{patient.id}/consent", json={"purposes": ["marketing"]}, headers=H(staff["doctor"])
    )
    assert bad.status_code == 422
    revoked = client.request(
        "DELETE", f"/patients/{patient.id}/consent", json={}, headers=H(staff["reception"])
    )
    assert revoked.status_code == 200, revoked.text
    assert revoked.json()["status"] == "revoked"
    assert revoked.json()["withdrawal_channel"] == "desk"
