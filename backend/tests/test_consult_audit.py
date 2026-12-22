"""Consult capture/verify: the audit row commits with the content it records,
and both routes are facility-scoped."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from app.db.models import AuditAction, AuditLog, ClinicalItem, ConsultNote, Facility, Patient
from app.governance import audit as audit_mod
from tests.conftest import bearer_for

NOTE_TEXT = "Complains of cough for 3 days. Started amoxicillin 500 mg TDS."


def _rows(db, since: int, action: AuditAction) -> list[AuditLog]:
    return list(
        db.execute(
            select(AuditLog)
            .where(AuditLog.seq > since, AuditLog.action == action)
            .order_by(AuditLog.seq)
        ).scalars()
    )


@pytest.fixture()
def patient(db) -> Patient:
    p = Patient(full_name="Ravi Teja", phone="9000000001")
    db.add(p)
    db.commit()
    db.refresh(p)
    return p


def _capture(client, doctor, patient):
    return client.post(
        f"/patients/{patient.id}/consult",
        data={"text": NOTE_TEXT},
        headers=bearer_for(doctor),
    )


def test_capture_writes_one_audit_row_with_the_note(client, make_user, db, patient, audit_start):
    doctor = make_user("doctor")
    resp = _capture(client, doctor, patient)
    assert resp.status_code == 201, resp.text
    rows = _rows(db, audit_start, AuditAction.capture_consult)
    assert len(rows) == 1  # written by the pipeline, not duplicated by audited()
    assert rows[0].resource_id == uuid.UUID(resp.json()["id"])
    assert rows[0].patient_id == patient.id
    assert rows[0].outcome == 201


def test_capture_draft_is_not_stored_when_audit_fails(client, make_user, db, patient, monkeypatch):
    doctor = make_user("doctor")

    def boom(*_a, **_k):
        raise RuntimeError("audit store down")

    monkeypatch.setattr(audit_mod, "_chain_tail", boom)
    resp = _capture(client, doctor, patient)
    assert resp.status_code == 500
    assert resp.json()["detail"]["code"] == "audit_unavailable"
    db.expire_all()
    notes = db.execute(select(ConsultNote).where(ConsultNote.patient_id == patient.id)).scalars().all()
    # The transcript and draft rolled back with the failed audit row.
    assert all(n.transcript is None and not n.sections for n in notes)


def test_verify_audit_commits_with_the_items(client, make_user, db, patient, audit_start, monkeypatch):
    doctor = make_user("doctor")
    note_id = _capture(client, doctor, patient).json()["id"]

    real = audit_mod._chain_tail

    def boom(*_a, **_k):
        raise RuntimeError("audit store down")

    monkeypatch.setattr(audit_mod, "_chain_tail", boom)
    failed = client.post(f"/consult/{note_id}/verify", json={}, headers=bearer_for(doctor))
    assert failed.status_code == 500
    db.expire_all()
    assert db.execute(
        select(ClinicalItem).where(ClinicalItem.patient_id == patient.id)
    ).first() is None

    monkeypatch.setattr(audit_mod, "_chain_tail", real)
    ok = client.post(f"/consult/{note_id}/verify", json={}, headers=bearer_for(doctor))
    assert ok.status_code == 200, ok.text
    rows = [r for r in _rows(db, audit_start, AuditAction.verify_consult) if r.outcome == 200]
    assert len(rows) == 1
    assert rows[0].resource_id == uuid.UUID(note_id)


def test_consult_routes_are_facility_scoped(client, make_user, db, patient):
    doctor = make_user("doctor")
    note_id = _capture(client, doctor, patient).json()["id"]
    other = Facility(id=uuid.uuid4(), name="Other Hospital", code="OTH")
    db.add(other)
    db.flush()
    stranger = Patient(full_name="Someone Else", facility_id=other.id)
    db.add(stranger)
    db.commit()

    resp = _capture(client, doctor, stranger)
    assert resp.status_code == 404
    # A doctor at another facility cannot verify this facility's note.
    outsider = make_user("doctor", assign_facility=False)
    from app.db.models import StaffAssignment

    db.add(StaffAssignment(user_id=outsider.id, facility_id=other.id, role_context="doctor"))
    db.commit()
    resp = client.post(f"/consult/{note_id}/verify", json={}, headers=bearer_for(outsider))
    assert resp.status_code == 404
