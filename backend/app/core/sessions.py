"""Login sessions, rotating refresh tokens and auth cookies.

Refresh rotation and reuse detection (OWASP / RFC 9700 style): every refresh
marks the presented token used and issues a new one in the same family (the
:class:`~app.db.security_models.AuthSession`). Presenting an already-used
token again means a copy is in someone else's hands, so the whole family is
revoked and both parties must sign in again.

Exception: two browser tabs racing the same refresh. If a used token comes
back within :data:`REUSE_GRACE_SECONDS` of being rotated and its successor
has not been used yet, the request is answered 409 ``refresh_race`` without
revoking anything; the browser already holds the successor cookie and simply
retries.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from fastapi import Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.request_context import get_request_context
from app.core.tokens import (
    ACCESS_COOKIE,
    CSRF_COOKIE,
    REFRESH_COOKIE,
    REFRESH_COOKIE_PATH,
    TYP_REFRESH,
    TokenError,
    create_access_token,
    create_refresh_token,
    decode_token,
    hash_token,
    new_csrf_token,
)
from app.db.models import User
from app.db.security_models import AuthSession, RefreshToken

REUSE_GRACE_SECONDS = 10


class RefreshError(Exception):
    def __init__(self, code: str, status_code: int = 401) -> None:
        super().__init__(code)
        self.code = code
        self.status_code = status_code


@dataclass
class IssuedTokens:
    session: AuthSession
    access_token: str
    refresh_token: str
    csrf_token: str


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _issue_refresh(db: Session, sess: AuthSession, user: User) -> tuple[RefreshToken, str]:
    jti = uuid.uuid4()
    expires = min(
        _now() + timedelta(days=settings.refresh_token_days),
        _aware(sess.expires_at) or _now(),
    )
    raw = create_refresh_token(user_id=user.id, session_id=sess.id, jti=jti, expires_at=expires)
    row = RefreshToken(
        id=jti,
        session_id=sess.id,
        token_hash=hash_token(raw),
        kid=settings.jwt_kid,
        expires_at=expires,
    )
    db.add(row)
    return row, raw


def start_session(db: Session, user: User, *, mfa_verified: bool) -> IssuedTokens:
    """Create a session plus its first refresh token (no commit)."""
    ctx = get_request_context()
    now = _now()
    sess = AuthSession(
        id=uuid.uuid4(),
        user_id=user.id,
        created_at=now,
        last_activity_at=now,
        expires_at=now + timedelta(days=settings.refresh_token_days),
        mfa_verified=mfa_verified,
        client_ip=ctx.client_ip,
        user_agent=(ctx.user_agent or "")[:256] or None,
    )
    db.add(sess)
    db.flush()
    _, refresh = _issue_refresh(db, sess, user)
    access = create_access_token(user_id=user.id, role=user.role.value, session_id=sess.id)
    return IssuedTokens(sess, access, refresh, new_csrf_token(sess.id))


def rotate(db: Session, raw_refresh: str | None) -> tuple[IssuedTokens, User]:
    """Exchange a refresh token for a new access/refresh pair.

    Raises :class:`RefreshError`. Commits the reuse revocation itself (the
    caller's 401 must not roll it back); otherwise leaves the commit to the
    caller.
    """
    if not raw_refresh:
        raise RefreshError("not_authenticated")
    try:
        claims = decode_token(raw_refresh, typ=TYP_REFRESH)
    except TokenError as exc:
        raise RefreshError(exc.code) from exc
    try:
        jti = uuid.UUID(str(claims.get("jti")))
    except ValueError as exc:
        raise RefreshError("invalid_token") from exc

    stmt = select(RefreshToken).where(RefreshToken.id == jti)
    if db.get_bind().dialect.name == "postgresql":
        stmt = stmt.with_for_update()
    token = db.execute(stmt).scalar_one_or_none()
    if token is None or token.token_hash != hash_token(raw_refresh):
        raise RefreshError("invalid_token")
    sess = db.get(AuthSession, token.session_id)
    if sess is None or str(sess.id) != str(claims.get("sid")):
        raise RefreshError("invalid_token")
    now = _now()
    if sess.revoked_at is not None or token.revoked_at is not None:
        raise RefreshError("session_revoked")

    if token.used_at is not None:
        successor = db.get(RefreshToken, token.replaced_by_id) if token.replaced_by_id else None
        used_at = _aware(token.used_at) or now
        if (
            successor is not None
            and successor.used_at is None
            and (now - used_at).total_seconds() <= REUSE_GRACE_SECONDS
        ):
            raise RefreshError("refresh_race", status_code=409)
        sess.revoked_at = now
        sess.revoked_reason = "reuse_detected"
        for live in db.execute(
            select(RefreshToken)
            .where(RefreshToken.session_id == sess.id)
            .where(RefreshToken.revoked_at.is_(None))
        ).scalars():
            live.revoked_at = now
        user = db.get(User, sess.user_id)
        from app.db.models import AuditAction
        from app.governance.audit import record_access

        record_access(
            db,
            actor=user,
            action=AuditAction.refresh_reuse,
            resource_type="session",
            resource_id=sess.id,
            reason="refresh_reuse",
            outcome=401,
        )
        db.commit()
        raise RefreshError("refresh_reuse")

    if (_aware(sess.expires_at) or now) <= now or (_aware(token.expires_at) or now) <= now:
        raise RefreshError("session_expired")
    from app.core.security import session_is_idle

    if session_is_idle(sess, now=now):
        sess.revoked_at = now
        sess.revoked_reason = "idle"
        db.commit()
        raise RefreshError("session_expired")

    user = db.get(User, sess.user_id)
    if user is None or not user.is_active:
        raise RefreshError("user_inactive")

    new_row, new_raw = _issue_refresh(db, sess, user)
    db.flush()
    token.used_at = now
    token.replaced_by_id = new_row.id
    sess.last_activity_at = now
    access = create_access_token(user_id=user.id, role=user.role.value, session_id=sess.id)
    return IssuedTokens(sess, access, new_raw, new_csrf_token(sess.id)), user


def revoke_session(db: Session, session_id: uuid.UUID, reason: str) -> None:
    sess = db.get(AuthSession, session_id)
    if sess is not None and sess.revoked_at is None:
        sess.revoked_at = _now()
        sess.revoked_reason = reason[:32]
        for live in db.execute(
            select(RefreshToken)
            .where(RefreshToken.session_id == session_id)
            .where(RefreshToken.revoked_at.is_(None))
        ).scalars():
            live.revoked_at = _now()


def set_auth_cookies(response: Response, issued: IssuedTokens) -> None:
    common = {
        "secure": settings.cookies_secure,
        "samesite": "lax",
        "domain": settings.cookie_domain or None,
    }
    response.set_cookie(
        ACCESS_COOKIE,
        issued.access_token,
        max_age=settings.access_token_minutes * 60,
        path="/",
        httponly=True,
        **common,
    )
    response.set_cookie(
        REFRESH_COOKIE,
        issued.refresh_token,
        max_age=settings.refresh_token_days * 86400,
        path=settings.refresh_cookie_path or REFRESH_COOKIE_PATH,
        httponly=True,
        **common,
    )
    # Readable by the frontend so it can echo it in X-CSRF-Token.
    response.set_cookie(
        CSRF_COOKIE,
        issued.csrf_token,
        max_age=settings.refresh_token_days * 86400,
        path="/",
        httponly=False,
        **common,
    )


def clear_auth_cookies(response: Response) -> None:
    domain = settings.cookie_domain or None
    for name, path in ((ACCESS_COOKIE, "/"), (REFRESH_COOKIE, settings.refresh_cookie_path or REFRESH_COOKIE_PATH), (CSRF_COOKIE, "/")):
        response.delete_cookie(
            name, path=path, domain=domain, secure=settings.cookies_secure, samesite="lax"
        )
