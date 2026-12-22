"""Admin account management and the create-admin bootstrap CLI."""

from __future__ import annotations

import io

import pytest
from sqlalchemy import select

from app.db.models import AuditAction, AuditLog, User
from tests.conftest import PASSWORD, bearer_for, login


@pytest.fixture()
def admin(make_user):
    return make_user("admin", mfa_enabled=True)


def _actions(db, since: int) -> list[AuditAction]:
    return [r.action for r in db.execute(select(AuditLog).where(AuditLog.seq > since).order_by(AuditLog.seq)).scalars()]


def test_admin_creates_user_with_one_time_password(client, admin, db, audit_start):
    resp = client.post(
        "/admin/users",
        json={"email": "New.Doctor@Hospital.test", "full_name": "Dr New", "role": "doctor"},
        headers=bearer_for(admin),
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["user"]["email"] == "new.doctor@hospital.test"
    assert body["user"]["must_change_password"] is True
    temporary = body["temporary_password"]
    assert "hashed_password" not in body["user"]

    first = login(client, "new.doctor@hospital.test", temporary)
    assert first.status_code == 200
    assert first.json()["user"]["must_change_password"] is True
    assert AuditAction.user_create in _actions(db, audit_start)

    dup = client.post(
        "/admin/users",
        json={"email": "new.doctor@HOSPITAL.test", "full_name": "Dup", "role": "doctor"},
        headers=bearer_for(admin),
    )
    assert dup.status_code == 409
    assert dup.json()["detail"]["code"] == "email_taken"


def test_deactivate_revokes_sessions_and_reactivate_restores(client, admin, make_user, db, audit_start):
    doctor = make_user("doctor")
    from fastapi.testclient import TestClient

    from app.main import app

    doctor_client = TestClient(app)
    assert login(doctor_client, doctor.email).status_code == 200

    resp = client.post(f"/admin/users/{doctor.id}/deactivate", headers=bearer_for(admin))
    assert resp.status_code == 200 and resp.json()["is_active"] is False
    assert doctor_client.get("/auth/me").status_code == 401
    assert login(client, doctor.email).status_code == 401

    resp = client.post(f"/admin/users/{doctor.id}/reactivate", headers=bearer_for(admin))
    assert resp.status_code == 200 and resp.json()["is_active"] is True
    client.cookies.clear()
    assert login(client, doctor.email).status_code == 200
    actions = _actions(db, audit_start)
    assert AuditAction.user_deactivate in actions and AuditAction.user_reactivate in actions


def test_reset_password_forces_change(client, admin, make_user, db):
    doctor = make_user("doctor")
    resp = client.post(f"/admin/users/{doctor.id}/reset-password", headers=bearer_for(admin))
    assert resp.status_code == 200
    temporary = resp.json()["temporary_password"]
    assert login(client, doctor.email).status_code == 401  # old password gone
    ok = login(client, doctor.email, temporary)
    assert ok.status_code == 200 and ok.json()["user"]["must_change_password"] is True


def test_unlock_clears_lockout(client, admin, make_user, db, security_settings):
    doctor = make_user("doctor")
    for _ in range(security_settings.lockout_threshold):
        login(client, doctor.email, "wrong wrong wrong wrong")
    assert login(client, doctor.email).status_code == 429
    resp = client.post(f"/admin/users/{doctor.id}/unlock", headers=bearer_for(admin))
    assert resp.status_code == 200
    assert login(client, doctor.email).status_code == 200


def test_change_role(client, admin, make_user, db):
    reception = make_user("reception")
    resp = client.post(f"/admin/users/{reception.id}/role", json={"role": "doctor"}, headers=bearer_for(admin))
    assert resp.status_code == 200 and resp.json()["role"] == "doctor"
    db.refresh(reception)
    assert reception.role.value == "doctor"


def test_admin_cannot_lock_themselves_out(client, admin):
    assert client.post(f"/admin/users/{admin.id}/deactivate", headers=bearer_for(admin)).status_code == 409
    resp = client.post(f"/admin/users/{admin.id}/role", json={"role": "doctor"}, headers=bearer_for(admin))
    assert resp.status_code == 409


def test_last_admin_is_protected(client, admin, make_user, db):
    import types
    import uuid

    from fastapi import HTTPException

    from app.api import admin as admin_api
    from app.schemas.user import RoleChange

    other = make_user("admin", mfa_enabled=True)
    # With two admins, one may demote the other.
    assert client.post(f"/admin/users/{other.id}/role", json={"role": "doctor"}, headers=bearer_for(admin)).status_code == 200
    # Defence in depth: even an actor that is not itself an active admin row
    # (e.g. a stale token) cannot remove the last one.
    ghost = types.SimpleNamespace(id=uuid.uuid4(), role=None)
    for call in (
        lambda: admin_api.deactivate_user(admin.id, ghost, db),
        lambda: admin_api.change_role(admin.id, ghost, db, RoleChange(role="doctor")),
    ):
        with pytest.raises(HTTPException) as info:
            call()
        assert info.value.detail["code"] == "last_admin"


def test_reset_mfa(client, admin, make_user, db):
    doctor = make_user("doctor", mfa_enabled=True, mfa_secret_encrypted="x")
    resp = client.post(f"/admin/users/{doctor.id}/reset-mfa", headers=bearer_for(admin))
    assert resp.status_code == 200 and resp.json()["mfa_enabled"] is False
    db.refresh(doctor)
    assert doctor.mfa_secret_encrypted is None


def test_admin_listing_has_no_secrets(client, admin, make_user):
    make_user("doctor")
    resp = client.get("/admin/users", headers=bearer_for(admin))
    assert resp.status_code == 200
    text = resp.text
    assert "hashed_password" not in text and "mfa_secret" not in text and "$argon2" not in text


def test_unknown_user_is_404(client, admin):
    import uuid

    resp = client.post(f"/admin/users/{uuid.uuid4()}/unlock", headers=bearer_for(admin))
    assert resp.status_code == 404
    assert resp.json()["detail"]["code"] == "user_not_found"


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def test_cli_create_admin_generates_password(session_factory, db, capsys, monkeypatch):
    from app import cli

    monkeypatch.setattr("sys.stdin", io.StringIO("\n"))
    assert cli.main(["create-admin", "--email", "Root@Hospital.test", "--name", "Root Admin"]) == 0
    out = capsys.readouterr().out
    password = out.strip().splitlines()[-2]
    user = db.execute(select(User).where(User.email == "root@hospital.test")).scalar_one()
    assert user.role.value == "admin" and user.must_change_password is True
    from app.core.passwords import verify_password

    assert verify_password(password, user.hashed_password)
    # Second run refuses a duplicate.
    monkeypatch.setattr("sys.stdin", io.StringIO("\n"))
    assert cli.main(["create-admin", "--email", "root@hospital.test", "--name", "Root"]) == 1


def test_cli_create_admin_with_supplied_password(session_factory, db, monkeypatch, capsys):
    from app import cli

    monkeypatch.setattr("sys.stdin", io.StringIO("password\n"))
    assert cli.main(["create-admin", "--email", "a@hospital.test", "--name", "A"]) == 2
    monkeypatch.setattr("sys.stdin", io.StringIO(PASSWORD + "\n"))
    assert cli.main(["create-admin", "--email", "a@hospital.test", "--name", "A"]) == 0
    assert PASSWORD not in capsys.readouterr().out
    user = db.execute(select(User).where(User.email == "a@hospital.test")).scalar_one()
    assert user.must_change_password is False


def test_cli_verify_audit(session_factory, capsys):
    from app import cli

    assert cli.main(["verify-audit"]) == 0
    assert '"ok": true' in capsys.readouterr().out
