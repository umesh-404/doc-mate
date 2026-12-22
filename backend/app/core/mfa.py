"""TOTP multi-factor authentication (RFC 6238, via ``pyotp``).

Secrets are generated with :func:`pyotp.random_base32` (160 bits) and stored
only Fernet-encrypted (``MFA_ENCRYPTION_KEY``; several comma-separated keys,
newest first, allow rotation through :class:`cryptography.fernet.MultiFernet`).
Outside production, when no key is configured, a key is derived from
``JWT_SECRET`` so development works out of the box; production refuses to
start without an explicit key.

Verification accepts the current 30-second step and one step either side for
clock drift, and records the accepted step so the same code cannot be replayed.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
from datetime import datetime, timezone

import pyotp
from cryptography.fernet import Fernet, InvalidToken, MultiFernet

from app.core.config import settings

VALID_WINDOW = 1


def _fernet() -> MultiFernet:
    raw = settings.mfa_encryption_key
    if raw:
        keys = [k.strip() for k in raw.split(",") if k.strip()]
    else:
        digest = hashlib.sha256(
            b"docmate-mfa-dev-key:" + settings.jwt_secret.encode("utf-8")
        ).digest()
        keys = [base64.urlsafe_b64encode(digest).decode("ascii")]
    return MultiFernet([Fernet(k) for k in keys])


def new_secret() -> str:
    return pyotp.random_base32()


def encrypt_secret(secret: str) -> str:
    return _fernet().encrypt(secret.encode("ascii")).decode("ascii")


def decrypt_secret(token: str | None) -> str | None:
    if not token:
        return None
    try:
        return _fernet().decrypt(token.encode("ascii")).decode("ascii")
    except (InvalidToken, ValueError):
        return None


def provisioning_uri(secret: str, account: str) -> str:
    return pyotp.TOTP(secret).provisioning_uri(
        name=account, issuer_name=settings.mfa_issuer
    )


def verify_code(
    secret: str, code: str | None, *, last_step: int | None, at: datetime | None = None
) -> int | None:
    """Return the matched time-step, or ``None`` when the code is invalid,
    malformed or a replay of an already-used step."""
    candidate = "".join(ch for ch in str(code or "") if ch.isdigit())
    if len(candidate) != 6:
        return None
    totp = pyotp.TOTP(secret)
    now = at or datetime.now(timezone.utc)
    current = totp.timecode(now)
    matched: int | None = None
    for offset in range(-VALID_WINDOW, VALID_WINDOW + 1):
        step = current + offset
        if hmac.compare_digest(totp.generate_otp(step), candidate):
            matched = step
    if matched is None:
        return None
    if last_step is not None and matched <= last_step:
        return None
    return matched


def current_code(secret: str, at: datetime | None = None) -> str:
    """The code for ``at`` (tests and the CLI only)."""
    return pyotp.TOTP(secret).at(at or datetime.now(timezone.utc))
