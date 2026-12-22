"""Authentication and authorization dependencies.

Who is calling
    :func:`get_current_user` accepts an access token from the
    ``Authorization: Bearer`` header (CLI, scripts, tests) or from the
    httpOnly ``dm_access`` cookie (the browser). Tokens issued by login carry
    a session id (``sid``); the session must be live and not idle for longer
    than ``SESSION_IDLE_MINUTES``, so logout, deactivation, password resets and
    refresh-token reuse end access immediately rather than at token expiry.
    The user (and role) is always re-read from the database.

Setup mode
    A user who must change their password, or whose role requires MFA that is
    not enrolled yet, can reach only the endpoints needed to fix that
    (:data:`SETUP_ALLOWED_PATHS`); everything else answers 403 with code
    ``password_change_required`` / ``mfa_enrollment_required``.

What they may do
    :func:`require_role` is the one helper routes use. Route-level policy is
    declared by action name in :mod:`app.core.authz` and applied with
    :func:`require_action`, which is ``require_role`` over the matrix entry.

This module also re-exports the password and token helpers that used to live
here (``hash_password``, ``verify_password``, ``create_access_token``,
``decode_access_token``) so existing imports keep working.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Annotated, Any

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.passwords import hash_password, verify_password  # noqa: F401 (re-export)
from app.core.tokens import (
    ACCESS_COOKIE,
    TYP_ACCESS,
    TokenError,
    create_access_token,  # noqa: F401 (re-export)
    decode_token,
)
from app.db.models import User, UserRole
from app.db.security_models import AuthSession
from app.db.session import get_db

# tokenUrl is informational for the OpenAPI docs "Authorize" button.
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="auth/login", auto_error=False)

#: Endpoints reachable while a user is in setup mode.
SETUP_ALLOWED_PATHS = frozenset(
    {
        "/auth/me",
        "/auth/logout",
        "/auth/refresh",
        "/auth/change-password",
        "/auth/mfa/setup",
        "/auth/mfa/verify",
    }
)

#: Session activity is persisted at most this often (seconds) to bound writes.
ACTIVITY_WRITE_INTERVAL_SECONDS = 60


def _unauthorized(code: str, message: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail={"code": code, "message": message},
        headers={"WWW-Authenticate": "Bearer"},
    )


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def role_value(user: Any) -> str:
    role = getattr(user, "role", None)
    return str(getattr(role, "value", role))


def mfa_required_for(user: Any) -> bool:
    return role_value(user) in settings.mfa_required_role_set


def setup_requirement(user: User) -> str | None:
    """Why ``user`` is in setup mode, or ``None``."""
    if user.must_change_password:
        return "password_change_required"
    if mfa_required_for(user) and not user.mfa_enabled:
        return "mfa_enrollment_required"
    return None


def decode_access_token(token: str) -> dict:
    """Decode and validate an access token, raising 401 on any failure."""
    try:
        return decode_token(token, typ=TYP_ACCESS)
    except TokenError as exc:
        raise _unauthorized(exc.code, "Invalid or expired token") from exc


def session_is_idle(sess: AuthSession, *, now: datetime | None = None) -> bool:
    now = now or utcnow()
    last = _aware(sess.last_activity_at) or now
    return now - last > timedelta(minutes=settings.session_idle_minutes)


def check_session(db: Session, session_id: str | uuid.UUID, *, touch: bool = True) -> AuthSession:
    """Load a live session or raise 401 (revoked, expired or idle)."""
    try:
        sid = uuid.UUID(str(session_id))
    except ValueError as exc:
        raise _unauthorized("invalid_token", "Invalid session") from exc
    sess = db.get(AuthSession, sid)
    now = utcnow()
    if sess is None or sess.revoked_at is not None:
        raise _unauthorized("session_revoked", "Session has ended; sign in again")
    if (_aware(sess.expires_at) or now) <= now:
        raise _unauthorized("session_expired", "Session has expired; sign in again")
    if session_is_idle(sess, now=now):
        sess.revoked_at = now
        sess.revoked_reason = "idle"
        db.commit()
        raise _unauthorized("session_expired", "Session timed out after inactivity")
    if touch:
        last = _aware(sess.last_activity_at) or now
        if (now - last).total_seconds() >= ACTIVITY_WRITE_INTERVAL_SECONDS:
            sess.last_activity_at = now
            db.commit()
    return sess


def revoke_user_sessions(
    db: Session,
    user_id: uuid.UUID,
    reason: str,
    *,
    except_session: uuid.UUID | None = None,
) -> int:
    """Revoke every live session of ``user_id`` (no commit)."""
    stmt = (
        update(AuthSession)
        .where(AuthSession.user_id == user_id)
        .where(AuthSession.revoked_at.is_(None))
        .values(revoked_at=utcnow(), revoked_reason=reason[:32])
    )
    if except_session is not None:
        stmt = stmt.where(AuthSession.id != except_session)
    return db.execute(stmt).rowcount or 0


def _token_from_request(request: Request, bearer: str | None) -> str | None:
    if bearer:
        return bearer
    return request.cookies.get(ACCESS_COOKIE)


def get_current_user(
    request: Request,
    token: Annotated[str | None, Depends(oauth2_scheme)],
    db: Annotated[Session, Depends(get_db)],
) -> User:
    """Resolve the authenticated user from the bearer header or access cookie."""
    raw = _token_from_request(request, token)
    if not raw:
        raise _unauthorized("not_authenticated", "Not authenticated")
    payload = decode_access_token(raw)
    user_id = payload.get("sub")
    if not user_id:
        raise _unauthorized("invalid_token", "Invalid token payload")
    try:
        uid = uuid.UUID(str(user_id))
    except ValueError as exc:
        raise _unauthorized("invalid_token", "Invalid token payload") from exc

    sid = payload.get("sid")
    if sid is not None:
        sess = check_session(db, sid)
        if sess.user_id != uid:
            raise _unauthorized("invalid_token", "Invalid session")
        request.state.session_id = sess.id

    user = db.execute(select(User).where(User.id == uid)).scalar_one_or_none()
    if user is None or not user.is_active:
        raise _unauthorized("user_inactive", "User not found or inactive")

    # Tokens issued before the last password change are dead even without a
    # session (e.g. long-lived bearer tokens minted for scripts).
    changed = _aware(user.password_changed_at)
    iat = payload.get("iat")
    if sid is None and changed is not None and iat is not None and iat < int(changed.timestamp()):
        raise _unauthorized("token_superseded", "Token predates a password change")

    requirement = setup_requirement(user)
    if requirement is not None:
        route = request.scope.get("route")
        path = getattr(route, "path", None) or request.url.path
        if path not in SETUP_ALLOWED_PATHS:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "code": requirement,
                    "message": (
                        "Change your password before continuing"
                        if requirement == "password_change_required"
                        else "Set up two-factor authentication before continuing"
                    ),
                },
            )
    request.state.user_id = user.id
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]


def require_role(*roles: UserRole | str):
    """Build a dependency that requires the user to hold one of ``roles``.

    The returned callable carries ``allowed_roles`` so tooling (the route
    policy test, the docs) can read the policy back.
    """
    allowed = frozenset(r.value if isinstance(r, UserRole) else str(r) for r in roles)

    def _dependency(user: CurrentUser) -> User:
        if role_value(user) not in allowed:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={"code": "insufficient_role", "message": "Insufficient role"},
            )
        return user

    _dependency.allowed_roles = allowed  # type: ignore[attr-defined]
    return _dependency


def require_action(action: str):
    """``require_role`` for the roles :mod:`app.core.authz` grants ``action``.

    Also runs the patient-scoping hook (:func:`app.core.authz.check_patient_scope`)
    for routes with a patient-identifying path parameter.
    """
    from app.core import authz

    roles = authz.roles_for(action)
    role_dep = require_role(*roles)

    # Default-value form on purpose: ``role_dep`` is a local name, which a
    # string annotation (``from __future__ import annotations``) cannot resolve.
    def _dependency(
        request: Request,
        user: User = Depends(role_dep),
        db: Session = Depends(get_db),
    ) -> User:
        params = dict(request.path_params or {})
        if "patient_id" not in params and "patient_id" in request.query_params:
            params["patient_id"] = request.query_params["patient_id"]
        authz.check_patient_scope(db, user, params, action)
        return user

    _dependency.allowed_roles = role_dep.allowed_roles  # type: ignore[attr-defined]
    _dependency.action = action  # type: ignore[attr-defined]
    return Depends(_dependency)
