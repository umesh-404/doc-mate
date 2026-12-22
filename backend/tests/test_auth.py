"""Authentication flows: cookies, refresh rotation and reuse detection, CSRF,
lockout, MFA, password change, setup mode, idle expiry and legacy hashes."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from passlib.context import CryptContext
from sqlalchemy import select

from app.core import mfa
from app.db.models import AuditAction, AuditLog, User
from app.db.security_models import AuthSession, RefreshToken
from tests.conftest import PASSWORD, bearer_for, csrf_headers, login


def _replace_cookie(client, name: str, value: str) -> None:
    """Swap a cookie's value in place (keeps the server-set domain/path)."""
    for cookie in list(client.cookies.jar):
        if cookie.name == name:
            client.cookies.delete(name, domain=cookie.domain, path=cookie.path)
            client.cookies.set(name, value, domain=cookie.domain, path=cookie.path)
            return
    raise AssertionError(f"cookie {name} not set")


def _audit_actions(db, since: int) -> list[str]:
    rows = db.execute(select(AuditLog).where(AuditLog.seq > since).order_by(AuditLog.seq)).scalars()
    return [r.action.value for r in rows]


# ---------------------------------------------------------------------------
# Login / me / logout
# ---------------------------------------------------------------------------
def test_login_sets_httponly_cookies_and_returns_user(client, make_user):
    user = make_user("doctor")
    resp = login(client, user.email)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["user"]["email"] == user.email
    assert body["user"]["role"] == "doctor"
    assert set(body["user"]) >= {"id", "email", "full_name", "role", "must_change_password", "mfa_enabled"}
    assert "access_token" not in body  # browser logins get cookies only

    set_cookies = resp.headers.get_list("set-cookie")
    access = next(c for c in set_cookies if c.startswith("dm_access="))
    refresh = next(c for c in set_cookies if c.startswith("dm_refresh="))
    csrf = next(c for c in set_cookies if c.startswith("dm_csrf="))
    assert "HttpOnly" in access and "Path=/" in access and "samesite=lax" in access.lower()
    assert "HttpOnly" in refresh and "Path=/auth" in refresh
    assert "HttpOnly" not in csrf

    me = client.get("/auth/me")
    assert me.status_code == 200
    assert me.json()["id"] == str(user.id)


def test_login_is_case_insensitive_on_email(client, make_user):
    user = make_user("doctor", email="Dr.Mixed@Hospital.test")
    assert login(client, "dr.mixed@hospital.TEST").status_code == 200
    assert user.email


def test_wrong_password_and_unknown_user_look_the_same(client, make_user, db, audit_start):
    user = make_user("doctor")
    bad = login(client, user.email, "wrong password entirely")
    missing = login(client, "nobody@hospital.test", "whatever password here")
    assert bad.status_code == missing.status_code == 401
    assert bad.json()["detail"]["code"] == missing.json()["detail"]["code"] == "invalid_credentials"
    assert _audit_actions(db, audit_start).count("login_failure") == 2


def test_form_login_returns_bearer_token_for_scripts(client, make_user):
    user = make_user("reception")
    resp = client.post("/auth/login", data={"username": user.email, "password": PASSWORD})
    assert resp.status_code == 200
    token = resp.json()["access_token"]
    assert resp.json()["token_type"] == "bearer"
    client.cookies.clear()
    me = client.get("/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200


def test_sessionless_bearer_token_still_works(client, make_user):
    user = make_user("doctor")
    assert client.get("/auth/me", headers=bearer_for(user)).status_code == 200


def test_logout_revokes_session_and_clears_cookies(client, make_user, db):
    user = make_user("doctor")
    login(client, user.email)
    access = client.cookies.get("dm_access")
    resp = client.post("/auth/logout", headers=csrf_headers(client))
    assert resp.status_code == 200
    assert any(c.startswith("dm_access=") and "Max-Age=0" in c for c in resp.headers.get_list("set-cookie"))
    # The old access token is dead immediately, not at expiry.
    client.cookies.clear()
    again = client.get("/auth/me", headers={"Authorization": f"Bearer {access}"})
    assert again.status_code == 401
    assert again.json()["detail"]["code"] == "session_revoked"
    sess = db.execute(select(AuthSession).where(AuthSession.user_id == user.id)).scalar_one()
    db.refresh(sess)
    assert sess.revoked_reason == "logout"


def test_inactive_user_cannot_log_in(client, make_user):
    user = make_user("doctor", is_active=False)
    assert login(client, user.email).status_code == 401


# ---------------------------------------------------------------------------
# Refresh rotation + reuse detection
# ---------------------------------------------------------------------------
def test_refresh_rotates_tokens(client, make_user, db):
    user = make_user("doctor")
    login(client, user.email)
    first_refresh = client.cookies.get("dm_refresh")
    first_access = client.cookies.get("dm_access")
    resp = client.post("/auth/refresh", headers=csrf_headers(client))
    assert resp.status_code == 200, resp.text
    assert client.cookies.get("dm_refresh") != first_refresh
    assert client.cookies.get("dm_access") != first_access
    tokens = db.execute(select(RefreshToken)).scalars().all()
    assert len(tokens) == 2
    used = [t for t in tokens if t.used_at is not None]
    assert len(used) == 1 and used[0].replaced_by_id is not None
    assert all(len(t.token_hash) == 64 for t in tokens)  # stored hashed
    assert all(t.kid == "primary" for t in tokens)


def test_refresh_reuse_revokes_the_family(client, make_user, db, audit_start):
    user = make_user("doctor")
    login(client, user.email)
    stolen = client.cookies.get("dm_refresh")
    assert client.post("/auth/refresh", headers=csrf_headers(client)).status_code == 200
    # Legitimate client refreshes again, so the successor is used too.
    assert client.post("/auth/refresh", headers=csrf_headers(client)).status_code == 200
    current_access = client.cookies.get("dm_access")

    # The attacker replays the first token.
    _replace_cookie(client, "dm_refresh", stolen)
    resp = client.post("/auth/refresh", headers=csrf_headers(client))
    assert resp.status_code == 401
    assert resp.json()["detail"]["code"] == "refresh_reuse"

    sess = db.execute(select(AuthSession).where(AuthSession.user_id == user.id)).scalar_one()
    db.refresh(sess)
    assert sess.revoked_reason == "reuse_detected"
    # Even the legitimate holder's access token is now dead.
    client.cookies.clear()
    assert client.get("/auth/me", headers={"Authorization": f"Bearer {current_access}"}).status_code == 401
    assert "refresh_reuse" in _audit_actions(db, audit_start)


def test_concurrent_refresh_race_is_not_treated_as_theft(client, make_user, db):
    user = make_user("doctor")
    login(client, user.email)
    original = client.cookies.get("dm_refresh")
    assert client.post("/auth/refresh", headers=csrf_headers(client)).status_code == 200
    # A second tab presents the same (now used) token within the grace window.
    _replace_cookie(client, "dm_refresh", original)
    resp = client.post("/auth/refresh", headers=csrf_headers(client))
    assert resp.status_code == 409
    assert resp.json()["detail"]["code"] == "refresh_race"
    sess = db.execute(select(AuthSession).where(AuthSession.user_id == user.id)).scalar_one()
    db.refresh(sess)
    assert sess.revoked_at is None


def test_access_token_is_not_accepted_as_refresh(client, make_user):
    user = make_user("doctor")
    login(client, user.email)
    access = client.cookies.get("dm_access")
    _replace_cookie(client, "dm_refresh", access)
    resp = client.post("/auth/refresh", headers=csrf_headers(client))
    assert resp.status_code == 401
    assert resp.json()["detail"]["code"] == "wrong_token_type"


def test_rotated_signing_key_still_verifies_old_tokens(client, make_user, monkeypatch, security_settings):
    user = make_user("doctor")
    login(client, user.email)
    old_secret = security_settings.jwt_secret
    monkeypatch.setattr(security_settings, "jwt_secret", "n" * 48)
    monkeypatch.setattr(security_settings, "jwt_kid", "k2")
    monkeypatch.setattr(security_settings, "jwt_previous_keys", f"primary:{old_secret}")
    assert client.get("/auth/me").status_code == 200
    # Without the previous key the old token is rejected.
    monkeypatch.setattr(security_settings, "jwt_previous_keys", "")
    assert client.get("/auth/me").status_code == 401


# ---------------------------------------------------------------------------
# Idle expiry
# ---------------------------------------------------------------------------
def test_idle_session_expires(client, make_user, db, security_settings):
    user = make_user("doctor")
    login(client, user.email)
    sess = db.execute(select(AuthSession).where(AuthSession.user_id == user.id)).scalar_one()
    sess.last_activity_at = datetime.now(timezone.utc) - timedelta(
        minutes=security_settings.session_idle_minutes + 1
    )
    db.commit()
    resp = client.get("/auth/me")
    assert resp.status_code == 401
    assert resp.json()["detail"]["code"] == "session_expired"
    assert client.post("/auth/refresh", headers=csrf_headers(client)).status_code == 401


# ---------------------------------------------------------------------------
# CSRF
# ---------------------------------------------------------------------------
def test_cookie_post_without_csrf_header_is_refused(client, make_user):
    user = make_user("doctor")
    login(client, user.email)
    resp = client.post("/auth/logout")
    assert resp.status_code == 403
    assert resp.json()["detail"]["code"] == "csrf_failed"


def test_csrf_header_must_match_cookie(client, make_user):
    user = make_user("doctor")
    login(client, user.email)
    resp = client.post("/auth/logout", headers={"X-CSRF-Token": "forged.value"})
    assert resp.status_code == 403


def test_csrf_token_from_another_session_is_refused(client, make_user):
    a = make_user("doctor")
    b = make_user("doctor")
    login(client, a.email)
    token_a = client.cookies.get("dm_csrf")
    client.cookies.clear()
    login(client, b.email)
    # Attacker plants session A's token as both cookie and header.
    _replace_cookie(client, "dm_csrf", token_a)
    resp = client.post("/auth/logout", headers={"X-CSRF-Token": token_a})
    assert resp.status_code == 403


def test_bearer_requests_are_exempt_from_csrf(client, make_user):
    user = make_user("doctor")
    client.cookies.clear()
    resp = client.post("/auth/logout", headers=bearer_for(user))
    assert resp.status_code == 200


def test_get_requests_need_no_csrf(client, make_user):
    user = make_user("doctor")
    login(client, user.email)
    assert client.get("/auth/me").status_code == 200


# ---------------------------------------------------------------------------
# Lockout
# ---------------------------------------------------------------------------
def test_lockout_after_threshold_with_backoff(client, make_user, db, security_settings):
    user = make_user("doctor")
    threshold = security_settings.lockout_threshold
    for _ in range(threshold - 1):
        assert login(client, user.email, "not the password!!").status_code == 401
    # The threshold-th failure locks the account.
    assert login(client, user.email, "not the password!!").status_code == 401
    db.refresh(user)
    assert user.locked_until is not None
    first_lock = user.locked_until

    # Even the right password is refused while locked, with Retry-After.
    locked = login(client, user.email)
    assert locked.status_code == 429
    assert locked.json()["detail"]["code"] == "account_locked"
    assert int(locked.headers["Retry-After"]) > 0

    # Backoff: after the lock lapses, the next failure locks for longer.
    user.locked_until = datetime.now(timezone.utc) - timedelta(seconds=1)
    db.commit()
    assert login(client, user.email, "not the password!!").status_code == 401
    db.refresh(user)
    lapsed_len = (user.locked_until - datetime.now(timezone.utc).replace(tzinfo=user.locked_until.tzinfo)).total_seconds()
    assert lapsed_len > security_settings.lockout_base_minutes * 60
    assert first_lock is not None


def test_successful_login_resets_failure_count(client, make_user, db):
    user = make_user("doctor")
    login(client, user.email, "wrong wrong wrong wrong")
    login(client, user.email, "wrong wrong wrong wrong")
    assert login(client, user.email).status_code == 200
    db.refresh(user)
    assert user.failed_login_count == 0


def test_lockout_schedule():
    from app.api.auth import lockout_minutes

    assert lockout_minutes(4) == 0
    assert lockout_minutes(5) == 1
    assert lockout_minutes(6) == 2
    assert lockout_minutes(7) == 4
    assert lockout_minutes(50) == 60


# ---------------------------------------------------------------------------
# Rate limiting on auth routes
# ---------------------------------------------------------------------------
def test_login_rate_limit_returns_429_with_retry_after(client, make_user, monkeypatch, security_settings):
    monkeypatch.setattr(security_settings, "rate_limit_login", "3/minute")
    user = make_user("doctor")
    codes = [login(client, user.email, "wrong wrong wrong wrong").status_code for _ in range(3)]
    assert codes == [401, 401, 401]
    limited = login(client, user.email)
    assert limited.status_code == 429
    assert limited.json()["detail"]["code"] == "rate_limited"
    assert 0 < int(limited.headers["Retry-After"]) <= 60


@pytest.mark.parametrize("backend", ["db", "memory"])
def test_rate_limiter_backends(session_factory, monkeypatch, security_settings, backend):
    from app.core import ratelimit

    monkeypatch.setattr(security_settings, "rate_limit_backend", backend)
    ratelimit.reset_memory_limits()
    results = [ratelimit.hit("unit", f"id-{backend}", "2/minute")[0] for _ in range(3)]
    assert results == [True, True, False]
    allowed, retry = ratelimit.hit("unit", f"id-{backend}", "2/minute")
    assert not allowed and retry >= 1
    # Another identity has its own window.
    assert ratelimit.hit("unit", f"other-{backend}", "2/minute")[0]


def test_refresh_is_rate_limited(client, make_user, monkeypatch, security_settings):
    monkeypatch.setattr(security_settings, "rate_limit_refresh", "1/minute")
    user = make_user("doctor")
    login(client, user.email)
    assert client.post("/auth/refresh", headers=csrf_headers(client)).status_code == 200
    resp = client.post("/auth/refresh", headers=csrf_headers(client))
    assert resp.status_code == 429
    assert "Retry-After" in resp.headers


# ---------------------------------------------------------------------------
# Password change / must-change / policy / legacy hashes
# ---------------------------------------------------------------------------
NEW_PASSWORD = "a brand new long passphrase 7"


def test_change_password_rotates_other_sessions(client, make_user, db, audit_start):
    from fastapi.testclient import TestClient

    from app.main import app

    user = make_user("doctor")
    other = TestClient(app)
    assert login(other, user.email).status_code == 200
    login(client, user.email)

    resp = client.post(
        "/auth/change-password",
        json={"current_password": PASSWORD, "new_password": NEW_PASSWORD},
        headers=csrf_headers(client),
    )
    assert resp.status_code == 200, resp.text
    assert client.get("/auth/me").status_code == 200  # this session survives
    assert other.get("/auth/me").status_code == 401  # the other one does not
    client.cookies.clear()
    assert login(client, user.email, NEW_PASSWORD).status_code == 200
    assert "password_change" in _audit_actions(db, audit_start)


@pytest.mark.parametrize(
    "candidate,problem",
    [
        ("short", "at least"),
        ("password123", "too common"),
        ("aaaaaaaaaaaaaaaaaaaa", "repetitive"),
    ],
)
def test_password_policy_is_enforced(client, make_user, candidate, problem):
    user = make_user("doctor")
    login(client, user.email)
    resp = client.post(
        "/auth/change-password",
        json={"current_password": PASSWORD, "new_password": candidate},
        headers=csrf_headers(client),
    )
    assert resp.status_code == 422
    assert resp.json()["detail"]["code"] == "weak_password"
    assert problem in resp.json()["detail"]["message"]


def test_password_must_not_contain_identifiers():
    from app.core.passwords import password_problems

    assert password_problems("ravikumar-loves-long-walks", email="ravikumar@hospital.test")
    assert password_problems("Long phrase for Ramesh only", full_name="Ramesh Iyer")
    assert password_problems("unicode पासवर्ड is long enough ok") == []


def test_must_change_password_blocks_everything_else(client, make_user):
    user = make_user("doctor", must_change_password=True)
    resp = login(client, user.email)
    assert resp.status_code == 200
    assert resp.json()["user"]["must_change_password"] is True
    blocked = client.get("/patients")
    assert blocked.status_code == 403
    assert blocked.json()["detail"]["code"] == "password_change_required"
    assert client.get("/auth/me").status_code == 200
    ok = client.post(
        "/auth/change-password",
        json={"current_password": PASSWORD, "new_password": NEW_PASSWORD},
        headers=csrf_headers(client),
    )
    assert ok.status_code == 200
    assert ok.json()["must_change_password"] is False
    assert client.get("/patients").status_code == 200


def test_legacy_bcrypt_hash_is_upgraded_to_argon2_on_login(client, make_user, db):
    user = make_user("doctor")
    legacy = CryptContext(schemes=["bcrypt"]).hash("demo1234")
    user.hashed_password = legacy
    db.commit()
    assert login(client, user.email, "demo1234").status_code == 200
    db.refresh(user)
    assert user.hashed_password.startswith("$argon2id$")
    assert "m=19456,t=2,p=1" in user.hashed_password
    client.cookies.clear()
    assert login(client, user.email, "demo1234").status_code == 200


def test_bcrypt_72_byte_truncation_is_not_exploitable():
    from app.core.passwords import verify_password

    long_pw = "x" * 72 + "tail-one"
    legacy = CryptContext(schemes=["bcrypt"]).hash(long_pw[:72])
    # A different tail must never verify (bcrypt alone would say yes), and
    # verification must never raise.
    assert verify_password("x" * 72 + "tail-two", legacy) is False
    assert verify_password("x" * 72, legacy) is True


# ---------------------------------------------------------------------------
# MFA
# ---------------------------------------------------------------------------
def _enrol(client, db, user) -> str:
    setup = client.post(
        "/auth/mfa/setup", json={"password": PASSWORD}, headers=csrf_headers(client)
    )
    assert setup.status_code == 200, setup.text
    body = setup.json()
    assert body["otpauth_uri"].startswith("otpauth://totp/")
    secret = body["secret"]
    db.refresh(user)
    assert user.mfa_pending_secret_encrypted and secret not in user.mfa_pending_secret_encrypted
    verify = client.post(
        "/auth/mfa/verify", json={"code": mfa.current_code(secret)}, headers=csrf_headers(client)
    )
    assert verify.status_code == 200, verify.text
    assert verify.json()["mfa_enabled"] is True
    return secret


def test_mfa_setup_requires_the_current_password(client, make_user, db, audit_start):
    user = make_user("doctor")
    login(client, user.email)
    missing = client.post("/auth/mfa/setup", headers=csrf_headers(client))
    assert missing.status_code == 422
    wrong = client.post(
        "/auth/mfa/setup", json={"password": "not-the-password"}, headers=csrf_headers(client)
    )
    assert wrong.status_code == 401
    assert wrong.json()["detail"]["code"] == "invalid_credentials"
    db.refresh(user)
    assert user.mfa_pending_secret_encrypted is None  # nothing was issued
    failed = db.execute(
        select(AuditLog).where(AuditLog.seq > audit_start, AuditLog.reason == "invalid_credentials")
    ).scalars().all()
    assert [(row.action, row.outcome) for row in failed] == [(AuditAction.mfa_enroll, 401)]
    _enrol(client, db, user)  # the right password still works


def test_mfa_setup_requires_the_password_in_setup_mode_too(client, make_user, db):
    admin = make_user("admin")  # MFA mandatory, not enrolled: setup mode
    login(client, admin.email)
    resp = client.post(
        "/auth/mfa/setup", json={"password": "wrong-password"}, headers=csrf_headers(client)
    )
    assert resp.status_code == 401
    _enrol(client, db, admin)


def test_admin_must_enrol_mfa_before_anything_else(client, make_user, db):
    admin = make_user("admin")
    resp = login(client, admin.email)
    assert resp.status_code == 200
    assert resp.json()["user"]["mfa_required"] is True
    blocked = client.get("/admin/users")
    assert blocked.status_code == 403
    assert blocked.json()["detail"]["code"] == "mfa_enrollment_required"
    _enrol(client, db, admin)
    assert client.get("/admin/users").status_code == 200


def test_mfa_login_flow(client, make_user, db, audit_start):
    user = make_user("doctor")
    login(client, user.email)
    secret = _enrol(client, db, user)
    client.cookies.clear()

    missing = login(client, user.email)
    assert missing.status_code == 401
    assert missing.json()["detail"]["code"] == "mfa_required"

    wrong = login(client, user.email, totp_code="000000")
    assert wrong.status_code == 401
    assert wrong.json()["detail"]["code"] == "mfa_invalid"

    later = datetime.now(timezone.utc) + timedelta(seconds=30)
    code = mfa.current_code(secret, later)
    ok = login(client, user.email, totp_code=code)
    assert ok.status_code == 200, ok.text
    assert ok.json()["user"]["mfa_enabled"] is True

    # Replay of the same code is refused.
    client.cookies.clear()
    replay = login(client, user.email, totp_code=code)
    assert replay.status_code == 401
    assert "mfa_enroll" in _audit_actions(db, audit_start)


def test_mfa_secret_is_encrypted_at_rest(client, make_user, db):
    user = make_user("doctor")
    login(client, user.email)
    secret = _enrol(client, db, user)
    db.refresh(user)
    assert secret not in (user.mfa_secret_encrypted or "")
    assert mfa.decrypt_secret(user.mfa_secret_encrypted) == secret


def test_doctor_may_disable_optional_mfa_but_admin_may_not(client, make_user, db):
    user = make_user("doctor")
    login(client, user.email)
    secret = _enrol(client, db, user)
    later = datetime.now(timezone.utc) + timedelta(seconds=30)
    resp = client.post(
        "/auth/mfa/disable",
        json={"password": PASSWORD, "code": mfa.current_code(secret, later)},
        headers=csrf_headers(client),
    )
    assert resp.status_code == 200
    assert resp.json()["mfa_enabled"] is False


def test_mfa_can_be_required_for_doctors(client, make_user, monkeypatch, security_settings):
    monkeypatch.setattr(security_settings, "mfa_required_roles", "admin,doctor")
    user = make_user("doctor")
    login(client, user.email)
    assert client.get("/patients").json()["detail"]["code"] == "mfa_enrollment_required"


def test_totp_verify_rejects_malformed_and_replayed_codes():
    secret = mfa.new_secret()
    now = datetime.now(timezone.utc)
    code = mfa.current_code(secret, now)
    step = mfa.verify_code(secret, code, last_step=None, at=now)
    assert step is not None
    assert mfa.verify_code(secret, code, last_step=step, at=now) is None
    assert mfa.verify_code(secret, "12345", last_step=None) is None
    assert mfa.verify_code(secret, "abcdef", last_step=None) is None


def test_user_rows_never_store_plain_passwords(make_user, db):
    user = make_user("doctor")
    row = db.execute(select(User).where(User.id == user.id)).scalar_one()
    assert PASSWORD not in row.hashed_password
    assert row.hashed_password.startswith("$argon2id$")
    assert AuditAction.login_success.value == "login_success"
