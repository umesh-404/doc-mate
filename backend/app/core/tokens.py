"""JWT signing with key ids, plus the cookie and CSRF primitives.

Every token carries a ``kid`` header naming the key that signed it. The current
key is ``JWT_SECRET`` under ``JWT_KID``; retired keys listed in
``JWT_PREVIOUS_KEYS`` ("kid:secret,...") still verify but never sign, so a key
can be rotated without logging everyone out: deploy the new key with the old
one listed as previous, wait ``REFRESH_TOKEN_DAYS``, then drop the old one.

Token types (``typ`` claim): ``access`` (short-lived, sent on every request)
and ``refresh`` (rotating, only sent to ``/auth``). A token of one type is
never accepted where the other is expected.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import jwt

from app.core.config import settings

ACCESS_COOKIE = "dm_access"
REFRESH_COOKIE = "dm_refresh"
CSRF_COOKIE = "dm_csrf"
CSRF_HEADER = "x-csrf-token"
REFRESH_COOKIE_PATH = "/auth"

TYP_ACCESS = "access"
TYP_REFRESH = "refresh"


class TokenError(Exception):
    """Invalid, expired, wrong-type or unknown-key token."""

    def __init__(self, code: str = "invalid_token") -> None:
        super().__init__(code)
        self.code = code


def _now() -> datetime:
    return datetime.now(timezone.utc)


def verification_keys() -> dict[str, str]:
    keys = {settings.jwt_kid: settings.jwt_secret}
    for item in (settings.jwt_previous_keys or "").split(","):
        kid, sep, secret = item.strip().partition(":")
        if sep and kid and secret and kid not in keys:
            keys[kid] = secret
    return keys


def _encode(claims: dict[str, Any]) -> str:
    return jwt.encode(
        claims,
        settings.jwt_secret,
        algorithm=settings.jwt_algorithm,
        headers={"kid": settings.jwt_kid},
    )


def create_access_token(
    *,
    user_id: str | uuid.UUID,
    role: str,
    session_id: str | uuid.UUID | None = None,
    minutes: int | None = None,
) -> str:
    """Signed short-lived access token. ``session_id`` ties it to a login."""
    now = _now()
    claims: dict[str, Any] = {
        "sub": str(user_id),
        "role": str(getattr(role, "value", role)),
        "typ": TYP_ACCESS,
        "jti": uuid.uuid4().hex,
        "iat": int(now.timestamp()),
        "exp": int(
            (now + timedelta(minutes=minutes or settings.access_token_minutes)).timestamp()
        ),
    }
    if session_id is not None:
        claims["sid"] = str(session_id)
    return _encode(claims)


def create_refresh_token(
    *, user_id: str | uuid.UUID, session_id: str | uuid.UUID, jti: uuid.UUID, expires_at: datetime
) -> str:
    now = _now()
    return _encode(
        {
            "sub": str(user_id),
            "sid": str(session_id),
            "typ": TYP_REFRESH,
            "jti": str(jti),
            "iat": int(now.timestamp()),
            "exp": int(expires_at.timestamp()),
        }
    )


def decode_token(token: str, *, typ: str, verify_exp: bool = True) -> dict[str, Any]:
    """Verify signature (by ``kid``), expiry and type. Raises :class:`TokenError`."""
    try:
        header = jwt.get_unverified_header(token)
    except jwt.PyJWTError as exc:
        raise TokenError() from exc
    keys = verification_keys()
    # Tokens minted before key ids existed carry no kid: try the current key.
    kid = header.get("kid") or settings.jwt_kid
    secret = keys.get(kid)
    if secret is None:
        raise TokenError("unknown_key")
    try:
        claims = jwt.decode(
            token,
            secret,
            algorithms=[settings.jwt_algorithm],
            options={"verify_exp": verify_exp, "require": ["sub", "exp"]},
        )
    except jwt.ExpiredSignatureError as exc:
        raise TokenError("token_expired") from exc
    except jwt.PyJWTError as exc:
        raise TokenError() from exc
    # Legacy access tokens have no typ; treat them as access tokens.
    if claims.get("typ", TYP_ACCESS) != typ:
        raise TokenError("wrong_token_type")
    return claims


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# CSRF (signed double-submit cookie, OWASP CSRF Prevention Cheat Sheet)
# ---------------------------------------------------------------------------
def _csrf_key() -> bytes:
    return hashlib.sha256(b"docmate-csrf:" + settings.jwt_secret.encode("utf-8")).digest()


def new_csrf_token(session_id: str | uuid.UUID) -> str:
    """``<nonce>.<hmac(sid.nonce)>``: random per issue, bound to the session."""
    nonce = secrets.token_urlsafe(24)
    mac = hmac.new(_csrf_key(), f"{session_id}.{nonce}".encode(), hashlib.sha256).hexdigest()
    return f"{nonce}.{mac}"


def csrf_token_valid(token: str | None, session_id: str | None) -> bool:
    if not token or "." not in token:
        return False
    nonce, _, mac = token.partition(".")
    if session_id is None:
        return bool(nonce and mac)
    expected = hmac.new(
        _csrf_key(), f"{session_id}.{nonce}".encode(), hashlib.sha256
    ).hexdigest()
    return hmac.compare_digest(expected, mac)
