"""Audit trail integrity: outcome after the handler, fail-closed writes,
same-transaction semantics, hash chain + verify endpoint, append-only trigger
(Postgres only), and coverage of previously unaudited PHI reads."""

from __future__ import annotations

import itertools
import uuid

import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.exc import DBAPIError

from app.db.models import AuditAction, AuditLog, Consent, Patient
from app.governance import audit as audit_mod
from app.governance.audit import record_access, verify_chain
from app.governance.audit_chain import compute_row_hash
from tests.conftest import TEST_DATABASE_URL, bearer_for, csrf_headers, login, requires_postgres


def _rows(db, since: int) -> list[AuditLog]:
    return list(
        db.execute(select(AuditLog).where(AuditLog.seq > since).order_by(AuditLog.seq)).scalars()
    )


@pytest.fixture()
def patient(db) -> Patient:
    p = Patient(full_name="Lakshmi Narayanan", phone="9876543210", abha_id="91-2345-6789-0123")
    db.add(p)
    db.commit()
    db.refresh(p)
    return p


# ---------------------------------------------------------------------------
# Outcome recorded after the handler
# ---------------------------------------------------------------------------
def test_successful_read_is_audited_with_200(client, make_user, db, patient, audit_start):
    doctor = make_user("doctor")
    resp = client.get(f"/patients/{patient.id}", headers=bearer_for(doctor))
    assert resp.status_code == 200
    views = [r for r in _rows(db, audit_start) if r.action == AuditAction.view_patient and r.reason is None]
    assert len(views) == 1
    row = views[0]
    assert row.outcome == 200
    assert row.patient_id == patient.id
    assert row.actor_user_id == doctor.id
    assert row.request_id and len(row.request_id) >= 8
    assert row.request_id == resp.headers["X-Request-ID"]


def test_missing_patient_is_audited_as_404_not_as_a_view(client, make_user, db, audit_start):
    doctor = make_user("doctor")
    missing = uuid.uuid4()
    resp = client.get(f"/patients/{missing}", headers=bearer_for(doctor))
    assert resp.status_code == 404
    rows = [r for r in _rows(db, audit_start) if r.action == AuditAction.view_patient]
    # The consent decision row (audit_only: outcome unknown at gate time) and
    # the route's own row, which records the real 404. Nothing claims a 200.
    assert [r.outcome for r in rows if r.reason is None] == [404]
    assert 200 not in [r.outcome for r in rows]


def test_consent_denial_is_audited_as_403(client, make_user, db, patient, audit_start, monkeypatch, security_settings):
    monkeypatch.setattr(security_settings, "consent_enforcement", "enforce")
    doctor = make_user("doctor")
    resp = client.get(f"/patients/{patient.id}", headers=bearer_for(doctor))
    assert resp.status_code == 403
    outcomes = [r.outcome for r in _rows(db, audit_start) if r.action == AuditAction.view_patient]
    assert outcomes and all(o == 403 for o in outcomes)


# ---------------------------------------------------------------------------
# Fail closed
# ---------------------------------------------------------------------------
def test_read_is_refused_when_audit_cannot_be_written(client, make_user, db, patient, monkeypatch):
    doctor = make_user("doctor")

    def boom(*a, **k):
        raise RuntimeError("audit store down")

    monkeypatch.setattr(audit_mod, "_chain_tail", boom)
    resp = client.get(f"/patients/{patient.id}", headers=bearer_for(doctor))
    assert resp.status_code == 500
    assert "Lakshmi" not in resp.text
    assert resp.json()["detail"]["code"] == "audit_unavailable"


def test_write_rolls_back_when_audit_fails(client, make_user, db, patient, monkeypatch):
    doctor = make_user("doctor")
    real = audit_mod._chain_tail

    def fail_for_consent(session):
        raise RuntimeError("audit store down")

    monkeypatch.setattr(audit_mod, "_chain_tail", fail_for_consent)
    resp = client.post(
        f"/patients/{patient.id}/consent", json={"scope": "full_record"}, headers=bearer_for(doctor)
    )
    assert resp.status_code == 500
    monkeypatch.setattr(audit_mod, "_chain_tail", real)
    db.expire_all()
    # Same transaction: no consent exists without its audit row.
    assert db.execute(select(Consent).where(Consent.patient_id == patient.id)).first() is None


def test_write_and_audit_commit_together(client, make_user, db, patient, audit_start):
    doctor = make_user("doctor")
    resp = client.post(
        f"/patients/{patient.id}/consent", json={"scope": "full_record"}, headers=bearer_for(doctor)
    )
    assert resp.status_code == 201
    grants = [r for r in _rows(db, audit_start) if r.action == AuditAction.consent_grant]
    assert len(grants) == 1  # recorded once, by the domain function, not twice
    assert grants[0].resource_id == uuid.UUID(resp.json()["id"])


# ---------------------------------------------------------------------------
# Hash chain
# ---------------------------------------------------------------------------
def test_rows_are_chained(db, make_user, audit_start):
    actor = make_user("doctor")
    for _ in range(3):
        record_access(db, actor=actor, action=AuditAction.view_patient, patient_id=uuid.uuid4())
    db.commit()
    rows = _rows(db, audit_start)
    assert [r.seq for r in rows] == list(range(audit_start + 1, audit_start + 4))
    for prev, row in itertools.pairwise(rows):
        assert row.prev_hash == prev.row_hash
    for row in rows:
        assert row.row_hash == compute_row_hash(row.prev_hash, row)
    assert verify_chain(db)["ok"] is True


@pytest.mark.skipif(bool(TEST_DATABASE_URL), reason="tampering needs UPDATE, which Postgres blocks")
def test_verify_detects_tampering(db, make_user):
    actor = make_user("doctor")
    for _ in range(4):
        record_access(db, actor=actor, action=AuditAction.view_patient, patient_id=uuid.uuid4())
    db.commit()
    victim = db.execute(select(AuditLog).where(AuditLog.seq == 2)).scalar_one()
    victim.reason = "routine_care"  # rewrite history
    db.commit()
    result = verify_chain(db)
    assert result["ok"] is False
    assert result["first_bad_seq"] == 2
    assert result["problem"] == "row_hash_mismatch"


@pytest.mark.skipif(bool(TEST_DATABASE_URL), reason="deleting needs DELETE, which Postgres blocks")
def test_verify_detects_deleted_rows(db, make_user):
    actor = make_user("doctor")
    for _ in range(3):
        record_access(db, actor=actor, action=AuditAction.view_patient)
    db.commit()
    db.execute(text("DELETE FROM audit_logs WHERE seq = 2"))
    db.commit()
    result = verify_chain(db)
    assert result["ok"] is False
    assert result["problem"] == "sequence_gap"


def test_admin_verify_endpoint(client, make_user, db, audit_start):
    admin = make_user("admin", mfa_enabled=True)
    doctor = make_user("doctor")
    record_access(db, actor=doctor, action=AuditAction.view_patient)
    db.commit()
    resp = client.get("/admin/audit/verify", headers=bearer_for(admin))
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True and body["checked"] >= 1
    assert client.get("/admin/audit/verify", headers=bearer_for(doctor)).status_code == 403
    assert AuditAction.audit_verify in [r.action for r in _rows(db, audit_start)]


# ---------------------------------------------------------------------------
# Append-only (Postgres trigger + grants)
# ---------------------------------------------------------------------------
@requires_postgres
def test_postgres_trigger_blocks_update_and_delete(db, make_user):
    actor = make_user("doctor")
    record_access(db, actor=actor, action=AuditAction.view_patient)
    db.commit()
    for statement in (
        "UPDATE audit_logs SET reason = 'other'",
        "DELETE FROM audit_logs",
        "TRUNCATE audit_logs",
    ):
        with pytest.raises(DBAPIError) as info:
            db.execute(text(statement))
            db.commit()
        db.rollback()
        assert "append-only" in str(info.value)
    assert verify_chain(db)["ok"] is True


@requires_postgres
def test_app_role_has_no_update_or_delete_privilege():
    role_url = TEST_DATABASE_URL.replace("docmate_owner:owner", "docmate_app:app")
    if role_url == TEST_DATABASE_URL:
        pytest.skip("test database URL does not use the docmate_owner role")
    eng = create_engine(role_url, future=True)
    try:
        with eng.connect() as conn:
            privileges = {
                row[0]
                for row in conn.execute(
                    text(
                        "SELECT privilege_type FROM information_schema.role_table_grants "
                        "WHERE table_name = 'audit_logs' AND grantee = 'docmate_app'"
                    )
                )
            }
            assert {"SELECT", "INSERT"} <= privileges
            assert not privileges & {"UPDATE", "DELETE", "TRUNCATE"}
            with pytest.raises(DBAPIError):
                conn.execute(text("DELETE FROM audit_logs"))
    finally:
        eng.dispose()


@requires_postgres
def test_concurrent_writers_keep_a_single_chain(session_factory, make_user, audit_start):
    """Two sessions appending at once still produce a gapless, unforked chain."""
    import threading

    actor = make_user("doctor")
    errors: list[BaseException] = []

    def writer():
        s = session_factory()
        try:
            for _ in range(10):
                record_access(s, actor=actor, action=AuditAction.view_patient)
                s.commit()
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)
        finally:
            s.close()

    threads = [threading.Thread(target=writer) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors
    check = session_factory()
    try:
        assert verify_chain(check)["ok"] is True
        assert len(_rows(check, audit_start)) == 40
    finally:
        check.close()


# ---------------------------------------------------------------------------
# Coverage of PHI reads that used to be unaudited
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "path,action",
    [
        ("/documents?patient_id={pid}", AuditAction.list_documents),
        ("/patients/{pid}/consult", AuditAction.view_consult_note),
        ("/patients/{pid}/interactions", AuditAction.view_clinical_data),
        ("/patients/{pid}/codes", AuditAction.view_clinical_data),
        ("/patients/{pid}/triage", AuditAction.view_triage),
        ("/patients/{pid}/consent", AuditAction.view_consent),
        ("/patients/{pid}/audit", AuditAction.view_audit),
        ("/patients", AuditAction.list_patients),
        ("/triage/queue", AuditAction.view_triage),
        ("/evaluation/benchmark", AuditAction.view_evaluation),
    ],
)
def test_phi_reads_are_audited(client, make_user, db, patient, audit_start, path, action):
    doctor = make_user("doctor")
    resp = client.get(path.format(pid=patient.id), headers=bearer_for(doctor))
    assert resp.status_code in (200, 404), resp.text
    rows = [r for r in _rows(db, audit_start) if r.action == action]
    assert rows, f"{path} wrote no {action.value} row"
    assert rows[-1].outcome == resp.status_code


def test_abha_lookup_audits_the_matched_patient_without_storing_the_id(client, make_user, db, patient, audit_start):
    reception = make_user("reception")
    resp = client.get(f"/abha/lookup?abha_id={patient.abha_id}", headers=bearer_for(reception))
    assert resp.status_code == 200
    assert resp.json()["name"] == "Lakshmi Narayanan"
    rows = [r for r in _rows(db, audit_start) if r.action == AuditAction.abha_lookup]
    assert rows and rows[-1].patient_id == patient.id
    blob = " ".join(str(getattr(rows[-1], c.name)) for c in AuditLog.__table__.columns)
    assert patient.abha_id not in blob and "Lakshmi" not in blob


def test_admin_cannot_use_abha_lookup(client, make_user, patient):
    admin = make_user("admin", mfa_enabled=True)
    resp = client.get(f"/abha/lookup?abha_id={patient.abha_id}", headers=bearer_for(admin))
    assert resp.status_code == 403
    assert "Lakshmi" not in resp.text


# ---------------------------------------------------------------------------
# Break-glass
# ---------------------------------------------------------------------------
def test_break_glass_is_doctor_only_and_audited(client, make_user, db, patient, audit_start, monkeypatch, security_settings):
    monkeypatch.setattr(security_settings, "consent_enforcement", "enforce")
    reception = make_user("reception")
    doctor = make_user("doctor")
    refused = client.get(
        f"/patients/{patient.id}?break_glass_reason=emergency_care", headers=bearer_for(reception)
    )
    assert refused.status_code == 403
    assert refused.json()["detail"]["code"] == "break_glass_forbidden"

    allowed = client.get(
        f"/patients/{patient.id}?break_glass_reason=emergency_care", headers=bearer_for(doctor)
    )
    assert allowed.status_code == 200
    rows = _rows(db, audit_start)
    bg = [r for r in rows if r.action == AuditAction.break_glass]
    assert [r.outcome for r in bg] == [403, 200]
    assert bg[-1].break_glass is True and bg[-1].reason == "emergency_care"
    assert bg[0].actor_user_id == reception.id and bg[0].break_glass is False


def test_cookie_session_reads_are_audited_too(client, make_user, db, patient, audit_start):
    doctor = make_user("doctor")
    login(client, doctor.email)
    assert client.get(f"/patients/{patient.id}").status_code == 200
    assert client.post("/auth/logout", headers=csrf_headers(client)).status_code == 200
    actions = [r.action for r in _rows(db, audit_start)]
    assert AuditAction.login_success in actions
    assert AuditAction.view_patient in actions
    assert AuditAction.logout in actions
