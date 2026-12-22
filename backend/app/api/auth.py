"""Authentication routes (contract: docs/api/auth-admin.md).

    POST /auth/login            JSON {email, password, totp_code?} or OAuth2 form
    POST /auth/refresh          rotate the refresh cookie (reuse detection)
    POST /auth/logout           revoke the session, clear cookies
    GET  /auth/me               the signed-in user
    POST /auth/change-password
    POST /auth/mfa/setup        {password} -> start TOTP enrolment {otpauth_uri, secret}
    POST /auth/mfa/verify       confirm enrolment with a code
    POST /auth/mfa/disable      (roles where MFA is optional)

Browsers authenticate with httpOnly cookies (``dm_access``, ``dm_refresh``)
plus a double-submit CSRF cookie; scripts send ``Authorization: Bearer``.
Password hashing is CPU-bound, so the work runs in the threadpool, never on
the event loop.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Annotated, Any

from fastapi import APIRouter, Body, Depends, Request, Response, status
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core import mfa, ratelimit
from app.core.config import settings
from app.core.errors import api_error
from app.core.passwords import (
    burn_verify_time,
    hash_password,
    password_problems,
    verify_and_upgrade,
)
from app.core.security import (
    CurrentUser,
    mfa_required_for,
    revoke_user_sessions,
    utcnow,
)
from app.core.sessions import (
    RefreshError,
    clear_auth_cookies,
    revoke_session,
    rotate,
    set_auth_cookies,
    start_session,
)
from app.core.tokens import (
    ACCESS_COOKIE,
    REFRESH_COOKIE,
    TYP_ACCESS,
    TYP_REFRESH,
    TokenError,
    decode_token,
)
from app.db.models import AuditAction, User
from app.db.security_models import AuthSession
from app.db.session import get_db
from app.governance.audit import record_access
from app.schemas.auth import (
    AuthUser,
    ChangePasswordRequest,
    LoginRequest,
    LoginResponse,
    MfaDisableRequest,
    MfaSetupRequest,
    MfaSetupResponse,
    MfaVerifyRequest,
    OkResponse,
)

router = APIRouter(prefix="/auth", tags=["auth"])

DbSession = Annotated[Session, Depends(get_db)]


def auth_user(user: User) -> AuthUser:
    return AuthUser(
        id=user.id,
        email=user.email,
        full_name=user.full_name,
        role=user.role,
        must_change_password=bool(user.must_change_password),
        mfa_enabled=bool(user.mfa_enabled),
        mfa_required=mfa_required_for(user),
    )


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


# ---------------------------------------------------------------------------
# Lockout
# ---------------------------------------------------------------------------
def lockout_minutes(failures: int) -> int:
    """Lock length after ``failures`` consecutive failures (0 = not locked).

    The threshold-th failure locks for LOCKOUT_BASE_MINUTES, each further
    failure doubles it, capped at LOCKOUT_MAX_MINUTES.
    """
    over = failures - settings.lockout_threshold
    if over < 0:
        return 0
    return min(settings.lockout_base_minutes * (2**over), settings.lockout_max_minutes)


def register_failure(db: Session, user: User, reason: str) -> None:
    user.failed_login_count = (user.failed_login_count or 0) + 1
    minutes = lockout_minutes(user.failed_login_count)
    if minutes:
        user.locked_until = utcnow() + timedelta(minutes=minutes)
    record_access(
        db,
        actor=user,
        action=AuditAction.login_failure,
        resource_type="user",
        resource_id=user.id,
        reason=reason,
        outcome=401,
        details={"count": user.failed_login_count},
    )
    db.commit()


def _invalid_credentials():
    return api_error(
        status.HTTP_401_UNAUTHORIZED, "invalid_credentials", "Incorrect email or password"
    )


# ---------------------------------------------------------------------------
# Login
# ---------------------------------------------------------------------------
async def _extract_credentials(request: Request) -> tuple[LoginRequest, bool]:
    """Read credentials from JSON or an OAuth2 form. Returns (creds, is_form)."""
    content_type = request.headers.get("content-type", "")
    try:
        if content_type.startswith("application/json"):
            body = await request.json()
            if not isinstance(body, dict):
                raise ValueError
            data: dict[str, Any] = {
                "email": body.get("email") or body.get("username"),
                "password": body.get("password"),
                "totp_code": body.get("totp_code"),
            }
            is_form = False
        else:
            form = await request.form()
            data = {
                "email": form.get("email") or form.get("username"),
                "password": form.get("password"),
                "totp_code": form.get("totp_code"),
            }
            is_form = True
        return LoginRequest(**{k: v for k, v in data.items() if v is not None}), is_form
    except (ValidationError, ValueError, TypeError):
        # ``from None``: the validation error echoes the submitted credentials.
        raise api_error(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "invalid_request",
            "email and password are required",
        ) from None


def _authenticate(db: Session, creds: LoginRequest) -> tuple[User, bool]:
    """Check password, lockout and MFA. Returns ``(user, mfa_verified)``."""
    email = creds.email.strip().lower()
    user = db.execute(
        select(User).where(func.lower(User.email) == email)
    ).scalar_one_or_none()
    if user is None:
        burn_verify_time(creds.password)
        record_access(
            db,
            action=AuditAction.login_failure,
            resource_type="user",
            reason="invalid_credentials",
            outcome=401,
        )
        db.commit()
        raise _invalid_credentials()

    now = utcnow()
    locked_until = _aware(user.locked_until)
    if locked_until is not None and locked_until > now:
        retry = max(1, int((locked_until - now).total_seconds()))
        record_access(
            db,
            actor=user,
            action=AuditAction.login_failure,
            resource_type="user",
            resource_id=user.id,
            reason="account_locked",
            outcome=429,
        )
        db.commit()
        raise api_error(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "account_locked",
            "Too many failed attempts; the account is temporarily locked",
            headers={"Retry-After": str(retry)},
            retry_after=retry,
        )

    ok, new_hash = verify_and_upgrade(creds.password, user.hashed_password)
    if not ok:
        register_failure(db, user, "invalid_credentials")
        raise _invalid_credentials()
    if not user.is_active:
        record_access(
            db,
            actor=user,
            action=AuditAction.login_failure,
            resource_type="user",
            resource_id=user.id,
            reason="account_inactive",
            outcome=401,
        )
        db.commit()
        raise _invalid_credentials()
    if new_hash:
        # Transparent upgrade of legacy bcrypt / outdated Argon2 parameters.
        user.hashed_password = new_hash

    mfa_verified = False
    if user.mfa_enabled:
        if not creds.totp_code:
            db.commit()  # persist a rehash, if any
            raise api_error(
                status.HTTP_401_UNAUTHORIZED,
                "mfa_required",
                "Enter the code from your authenticator app",
            )
        secret = mfa.decrypt_secret(user.mfa_secret_encrypted)
        step = (
            mfa.verify_code(secret, creds.totp_code, last_step=user.mfa_last_step)
            if secret
            else None
        )
        if step is None:
            register_failure(db, user, "mfa_invalid")
            raise api_error(
                status.HTTP_401_UNAUTHORIZED, "mfa_invalid", "The code is not valid"
            )
        user.mfa_last_step = step
        mfa_verified = True

    user.failed_login_count = 0
    user.locked_until = None
    user.last_login_at = now
    return user, mfa_verified


def _login_sync(db: Session, creds: LoginRequest) -> tuple[User, Any]:
    user, mfa_verified = _authenticate(db, creds)
    issued = start_session(db, user, mfa_verified=mfa_verified)
    record_access(
        db,
        actor=user,
        action=AuditAction.login_success,
        resource_type="session",
        resource_id=issued.session.id,
        outcome=200,
    )
    db.commit()
    db.refresh(user)
    return user, issued


@router.post("/login", response_model=LoginResponse, response_model_exclude_none=True)
async def login(request: Request, response: Response, db: DbSession) -> LoginResponse:
    creds, is_form = await _extract_credentials(request)
    ip = ratelimit.client_ip(request)
    await run_in_threadpool(ratelimit.enforce, "login_ip", ip, settings.rate_limit_login_ip)
    await run_in_threadpool(
        ratelimit.enforce, "login_account", creds.email.strip().lower(), settings.rate_limit_login
    )
    if creds.totp_code:
        await run_in_threadpool(
            ratelimit.enforce, "mfa", creds.email.strip().lower(), settings.rate_limit_mfa
        )
    user, issued = await run_in_threadpool(_login_sync, db, creds)
    set_auth_cookies(response, issued)
    body = LoginResponse(user=auth_user(user))
    if is_form:
        body.access_token = issued.access_token
        body.token_type = "bearer"
        body.role = user.role
    return body


# ---------------------------------------------------------------------------
# Refresh / logout
# ---------------------------------------------------------------------------
@router.post(
    "/refresh",
    response_model=LoginResponse,
    response_model_exclude_none=True,
    dependencies=[ratelimit.rate_limit("refresh", "rate_limit_refresh")],
)
def refresh(request: Request, response: Response, db: DbSession):
    raw = request.cookies.get(REFRESH_COOKIE)
    try:
        issued, user = rotate(db, raw)
    except RefreshError as exc:
        db.rollback()
        message = (
            "Refresh already in progress; retry"
            if exc.status_code == 409
            else "Session has ended; sign in again"
        )
        failed = JSONResponse(
            status_code=exc.status_code,
            content={"detail": {"code": exc.code, "message": message}},
        )
        if exc.status_code == 401:
            clear_auth_cookies(failed)
        return failed
    db.commit()
    set_auth_cookies(response, issued)
    return LoginResponse(user=auth_user(user))


def _session_from_request(request: Request) -> uuid.UUID | None:
    candidates = []
    header = request.headers.get("authorization", "")
    if header.lower().startswith("bearer "):
        candidates.append((header[7:].strip(), TYP_ACCESS))
    candidates.append((request.cookies.get(ACCESS_COOKIE), TYP_ACCESS))
    candidates.append((request.cookies.get(REFRESH_COOKIE), TYP_REFRESH))
    for raw, typ in candidates:
        if not raw:
            continue
        try:
            claims = decode_token(raw, typ=typ, verify_exp=False)
            return uuid.UUID(str(claims["sid"]))
        except (TokenError, KeyError, ValueError):
            continue
    return None


@router.post("/logout", response_model=OkResponse)
def logout(request: Request, response: Response, db: DbSession) -> OkResponse:
    """Always succeeds; revokes the session when one is identifiable."""
    sid = _session_from_request(request)
    if sid is not None:
        sess = db.get(AuthSession, sid)
        if sess is not None and sess.revoked_at is None:
            revoke_session(db, sid, "logout")
            user = db.get(User, sess.user_id)
            record_access(
                db,
                actor=user,
                action=AuditAction.logout,
                resource_type="session",
                resource_id=sid,
                outcome=200,
            )
            db.commit()
    clear_auth_cookies(response)
    return OkResponse()


# ---------------------------------------------------------------------------
# Self-service
# ---------------------------------------------------------------------------
@router.get("/me", response_model=AuthUser)
def me(user: CurrentUser) -> AuthUser:
    return auth_user(user)


def _policy_error(problems: list[str]):
    return api_error(
        status.HTTP_422_UNPROCESSABLE_CONTENT,
        "weak_password",
        "Password " + "; ".join(problems),
        problems=problems,
    )


@router.post("/change-password", response_model=AuthUser)
def change_password(
    request: Request,
    user: CurrentUser,
    db: DbSession,
    payload: Annotated[ChangePasswordRequest, Body()],
) -> AuthUser:
    ratelimit.enforce("change_password", f"user:{user.id}", settings.rate_limit_login)
    ok, _ = verify_and_upgrade(payload.current_password, user.hashed_password)
    if not ok:
        raise api_error(
            status.HTTP_401_UNAUTHORIZED,
            "invalid_credentials",
            "Current password is incorrect",
        )
    problems = password_problems(
        payload.new_password, email=user.email, full_name=user.full_name
    )
    if payload.new_password == payload.current_password:
        problems.append("must differ from the current password")
    if problems:
        raise _policy_error(problems)
    user.hashed_password = hash_password(payload.new_password)
    user.must_change_password = False
    user.password_changed_at = utcnow()
    current_sid = getattr(request.state, "session_id", None)
    revoke_user_sessions(db, user.id, "password_change", except_session=current_sid)
    record_access(
        db,
        actor=user,
        action=AuditAction.password_change,
        resource_type="user",
        resource_id=user.id,
        reason="self_service",
    )
    db.commit()
    db.refresh(user)
    return auth_user(user)


@router.post("/mfa/setup", response_model=MfaSetupResponse)
def mfa_setup(
    user: CurrentUser,
    db: DbSession,
    payload: Annotated[MfaSetupRequest, Body()],
) -> MfaSetupResponse:
    ratelimit.enforce("mfa_setup", f"user:{user.id}", settings.rate_limit_mfa)
    if user.mfa_enabled:
        raise api_error(status.HTTP_409_CONFLICT, "mfa_already_enabled", "MFA is already on")
    # Re-authenticate: whoever holds a stolen session cookie must not be able
    # to bind their own authenticator to the account.
    ok, _ = verify_and_upgrade(payload.password, user.hashed_password)
    if not ok:
        record_access(
            db,
            actor=user,
            action=AuditAction.mfa_enroll,
            resource_type="user",
            resource_id=user.id,
            reason="invalid_credentials",
            outcome=401,
        )
        db.commit()
        raise api_error(
            status.HTTP_401_UNAUTHORIZED,
            "invalid_credentials",
            "Current password is incorrect",
        )
    secret = mfa.new_secret()
    user.mfa_pending_secret_encrypted = mfa.encrypt_secret(secret)
    db.commit()
    return MfaSetupResponse(
        otpauth_uri=mfa.provisioning_uri(secret, user.email), secret=secret
    )


@router.post("/mfa/verify", response_model=AuthUser)
def mfa_verify(
    request: Request,
    user: CurrentUser,
    db: DbSession,
    payload: Annotated[MfaVerifyRequest, Body()],
) -> AuthUser:
    ratelimit.enforce("mfa", f"user:{user.id}", settings.rate_limit_mfa)
    secret = mfa.decrypt_secret(user.mfa_pending_secret_encrypted)
    if not secret:
        raise api_error(status.HTTP_409_CONFLICT, "mfa_not_pending", "Start MFA setup first")
    step = mfa.verify_code(secret, payload.code, last_step=None)
    if step is None:
        raise api_error(status.HTTP_401_UNAUTHORIZED, "mfa_invalid", "The code is not valid")
    user.mfa_secret_encrypted = user.mfa_pending_secret_encrypted
    user.mfa_pending_secret_encrypted = None
    user.mfa_enabled = True
    user.mfa_last_step = step
    sid = getattr(request.state, "session_id", None)
    if sid is not None:
        sess = db.get(AuthSession, sid)
        if sess is not None:
            sess.mfa_verified = True
    record_access(
        db,
        actor=user,
        action=AuditAction.mfa_enroll,
        resource_type="user",
        resource_id=user.id,
        reason="self_service",
    )
    db.commit()
    db.refresh(user)
    return auth_user(user)


@router.post("/mfa/disable", response_model=AuthUser)
def mfa_disable(
    user: CurrentUser,
    db: DbSession,
    payload: Annotated[MfaDisableRequest, Body()],
) -> AuthUser:
    ratelimit.enforce("mfa", f"user:{user.id}", settings.rate_limit_mfa)
    if mfa_required_for(user):
        raise api_error(
            status.HTTP_403_FORBIDDEN, "mfa_required_for_role", "MFA is mandatory for your role"
        )
    if not user.mfa_enabled:
        raise api_error(status.HTTP_409_CONFLICT, "mfa_not_enabled", "MFA is not enabled")
    ok, _ = verify_and_upgrade(payload.password, user.hashed_password)
    secret = mfa.decrypt_secret(user.mfa_secret_encrypted)
    step = mfa.verify_code(secret, payload.code, last_step=user.mfa_last_step) if secret else None
    if not ok or step is None:
        raise api_error(status.HTTP_401_UNAUTHORIZED, "invalid_credentials", "Password or code is not valid")
    user.mfa_enabled = False
    user.mfa_secret_encrypted = None
    user.mfa_last_step = None
    record_access(
        db,
        actor=user,
        action=AuditAction.mfa_disable,
        resource_type="user",
        resource_id=user.id,
        reason="self_service",
    )
    db.commit()
    db.refresh(user)
    return auth_user(user)
