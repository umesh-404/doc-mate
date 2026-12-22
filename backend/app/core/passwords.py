"""Password hashing and policy.

Hashing: Argon2id via ``pwdlib`` (the maintained successor recommended in
place of ``passlib``, which is unmaintained and broken on Python 3.13). The
parameters are the OWASP Password Storage Cheat Sheet baseline (m=19 MiB, t=2,
p=1), chosen over argon2-cffi's 64 MiB default to bound memory on a small VPS
where several logins may hash concurrently.

Legacy bcrypt hashes (``$2b$...``, written by the old passlib setup) still
verify, and :func:`verify_and_upgrade` returns a fresh Argon2id hash for them
so callers can store it: existing users migrate transparently at next login.

Policy follows NIST SP 800-63B-4: length is what matters (15+ characters by
default because passwords are the only factor for most staff), no
composition rules, any Unicode accepted, and screening against a blocklist of
common passwords and against the user's own identifiers.
"""

from __future__ import annotations

import unicodedata
from functools import lru_cache
from importlib import resources

from pwdlib import PasswordHash
from pwdlib.hashers.argon2 import Argon2Hasher
from pwdlib.hashers.bcrypt import BcryptHasher

from app.core.config import settings

ARGON2_TIME_COST = 2
ARGON2_MEMORY_KIB = 19_456
ARGON2_PARALLELISM = 1

_hasher = PasswordHash(
    (
        Argon2Hasher(
            time_cost=ARGON2_TIME_COST,
            memory_cost=ARGON2_MEMORY_KIB,
            parallelism=ARGON2_PARALLELISM,
        ),
        BcryptHasher(),
    )
)

# Verified against when the account does not exist, so a missing user costs the
# same time as a wrong password (no user enumeration by timing).
_DUMMY_HASH = _hasher.hash("timing-equaliser-not-a-real-password")


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(plain: str, hashed: str | None) -> bool:
    ok, _ = verify_and_upgrade(plain, hashed)
    return ok


def verify_and_upgrade(plain: str, hashed: str | None) -> tuple[bool, str | None]:
    """Verify ``plain``; return ``(ok, new_hash_or_None)``.

    ``new_hash`` is set when the stored hash is bcrypt or uses outdated Argon2
    parameters and should be replaced. Never raises on malformed input.
    """
    if not hashed:
        _hasher.verify(plain or "", _DUMMY_HASH)
        return False, None
    if hashed.startswith("$2") and len((plain or "").encode("utf-8")) > 72:
        # bcrypt silently ignores bytes past 72, so a different tail would
        # verify. Refuse instead; such legacy users get an admin reset.
        burn_verify_time(plain)
        return False, None
    try:
        return _hasher.verify_and_update(plain, hashed)
    except Exception:  # noqa: BLE001 - unknown hash format, >72-byte bcrypt input
        return False, None


def burn_verify_time(plain: str) -> None:
    """Spend one verification's worth of time (unknown-user path)."""
    try:
        _hasher.verify(plain or "", _DUMMY_HASH)
    except Exception:  # noqa: BLE001
        pass


@lru_cache
def _blocklist() -> frozenset[str]:
    text = (
        resources.files("app.core")
        .joinpath("data/common_passwords.txt")
        .read_text(encoding="utf-8")
    )
    return frozenset(
        line.strip().lower()
        for line in text.splitlines()
        if line.strip() and not line.startswith("#")
    )


def password_problems(
    password: str, *, email: str | None = None, full_name: str | None = None
) -> list[str]:
    """Return the policy violations for ``password`` (empty list = acceptable).

    Messages describe the rule, never echo the password.
    """
    problems: list[str] = []
    pw = unicodedata.normalize("NFKC", password or "")
    length = len(pw)
    if length < settings.password_min_length:
        problems.append(
            f"must be at least {settings.password_min_length} characters"
        )
    if length > settings.password_max_length:
        problems.append(
            f"must be at most {settings.password_max_length} characters"
        )
    lowered = pw.lower()
    if lowered in _blocklist() or lowered.strip("0123456789!@#$%.") in _blocklist():
        problems.append("is too common")
    if len(set(lowered)) < 4 and length:
        problems.append("is too repetitive")
    identifiers: list[str] = []
    if email:
        local = email.split("@", 1)[0].lower()
        if len(local) >= 4:
            identifiers.append(local)
    if full_name:
        identifiers.extend(p.lower() for p in full_name.split() if len(p) >= 4)
    if any(ident in lowered for ident in identifiers):
        problems.append("must not contain your name or email")
    return problems


_TEMP_ALPHABET = "abcdefghjkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def generate_temporary_password(groups: int = 4, size: int = 5) -> str:
    """A one-time password like ``k7Qd2-Mx9pA-...`` (~115 bits), shown once."""
    import secrets

    return "-".join(
        "".join(secrets.choice(_TEMP_ALPHABET) for _ in range(size)) for _ in range(groups)
    )
