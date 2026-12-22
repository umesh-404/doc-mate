"""Application-level rate limiting.

Backends (``RATE_LIMIT_BACKEND``):

``db`` (default)
    Fixed-window counters in the ``rate_limit_hits`` table, incremented with a
    single atomic ``INSERT ... ON CONFLICT DO UPDATE ... RETURNING``. Every
    Uvicorn worker and every API container shares the same counters, so
    "5 logins per minute" means 5, not 5 x workers. This is what production
    uses: we already run Postgres, the limited routes are low-volume (login,
    refresh, MFA, LLM calls), and one indexed upsert per limited request is
    cheap. Counters are written on their own connection and committed
    immediately, so a failed request (a wrong password) still counts.

``memory``
    The ``limits`` library's in-process storage. Counters are per worker, so
    the effective limit is the configured limit times the worker count. Use
    it for tests and single-process development only.

Limits are written ``"<count>/<period>"`` (``limits`` notation, e.g.
``5/minute``, ``100/hour``). A refused request gets 429 with ``Retry-After``.

Identities are hashed (SHA-256, truncated) before they become keys, so an
email address typed at the login form is not stored in clear.

If the counter store itself fails the limiter fails open (logs, lets the
request through): a database hiccup must not lock every clinician out. The
per-account lockout in :mod:`app.api.auth` is persisted on the user row and is
unaffected.
"""

from __future__ import annotations

import hashlib
import logging
import math
import random
import time
from datetime import datetime, timedelta, timezone
from typing import Callable

from fastapi import Depends, Request
from limits import RateLimitItem, parse
from limits.storage import MemoryStorage
from limits.strategies import FixedWindowRateLimiter
from sqlalchemy import delete
from sqlalchemy.engine import Engine

from app.core.config import settings
from app.core.errors import api_error
from app.db.security_models import RateLimitHit

logger = logging.getLogger("docmate.ratelimit")

_memory_storage = MemoryStorage()
_memory_limiter = FixedWindowRateLimiter(_memory_storage)


def reset_memory_limits() -> None:
    _memory_storage.reset()


def _identity_hash(identity: str) -> str:
    return hashlib.sha256(identity.encode("utf-8")).hexdigest()[:32]


def _engine() -> Engine:
    from app.db.session import get_engine

    return get_engine()


def _db_hit(item: RateLimitItem, key: str) -> tuple[bool, int]:
    """Count one hit; return ``(allowed, retry_after_seconds)``."""
    period = item.get_expiry()
    now = time.time()
    window = int(now // period)
    window_end = (window + 1) * period
    row_key = f"{key}:{window}"[:200]
    expires = datetime.fromtimestamp(window_end, tz=timezone.utc)
    engine = _engine()
    if engine.dialect.name == "postgresql":
        from sqlalchemy.dialects.postgresql import insert
    else:
        from sqlalchemy.dialects.sqlite import insert
    stmt = insert(RateLimitHit).values(key=row_key, count=1, expires_at=expires)
    stmt = stmt.on_conflict_do_update(
        index_elements=[RateLimitHit.key],
        set_={"count": RateLimitHit.count + 1},
    ).returning(RateLimitHit.count)
    with engine.begin() as conn:
        count = conn.execute(stmt).scalar_one()
        if random.random() < 0.01:  # opportunistic cleanup of old windows
            conn.execute(
                delete(RateLimitHit).where(
                    RateLimitHit.expires_at < datetime.now(timezone.utc) - timedelta(minutes=5)
                )
            )
    retry = max(1, math.ceil(window_end - now))
    return count <= item.amount, retry


def _memory_hit(item: RateLimitItem, key: str) -> tuple[bool, int]:
    allowed = _memory_limiter.hit(item, key)
    if allowed:
        return True, 0
    reset_at, _remaining = _memory_limiter.get_window_stats(item, key)
    return False, max(1, math.ceil(reset_at - time.time()))


def hit(scope: str, identity: str, limit: str) -> tuple[bool, int]:
    """Register one request for ``identity`` under ``scope``.

    Returns ``(allowed, retry_after_seconds)``. Fails open on storage errors.
    """
    if not limit or limit.strip().lower() in ("off", "none", "0"):
        return True, 0
    item = parse(limit)
    key = f"rl:{scope}:{_identity_hash(identity)}"
    backend = (settings.rate_limit_backend or "db").strip().lower()
    try:
        if backend == "memory":
            return _memory_hit(item, key)
        return _db_hit(item, key)
    except Exception:  # noqa: BLE001 - never lock everyone out on a store error
        logger.warning("rate limit store unavailable scope=%s", scope)
        return True, 0


def enforce(scope: str, identity: str, limit: str) -> None:
    """Raise 429 with ``Retry-After`` when the limit is exceeded."""
    allowed, retry = hit(scope, identity, limit)
    if not allowed:
        raise api_error(
            429,
            "rate_limited",
            "Too many requests; try again later",
            headers={"Retry-After": str(retry)},
            retry_after=retry,
        )


def client_ip(request: Request) -> str:
    """The client address as seen by Uvicorn.

    Behind Caddy, Uvicorn's ``--proxy-headers --forwarded-allow-ips`` (set to
    the proxy's network only) rewrites this from ``X-Forwarded-For``; the
    header is never parsed here, so it cannot be spoofed by clients.
    """
    return request.client.host if request.client else "unknown"


def rate_limit(scope: str, limit_setting: str, *, per: str = "ip") -> Depends:
    """Dependency limiting a route per client IP (``per="ip"``) or per
    authenticated user (``per="user"``, falls back to IP)."""

    def _limit() -> str:
        return str(getattr(settings, limit_setting))

    if per == "user":
        from app.core.security import get_current_user

        def _dep_user(request: Request, user=Depends(get_current_user)) -> None:  # noqa: ANN001
            enforce(scope, f"user:{user.id}", _limit())

        return Depends(_dep_user)

    def _dep_ip(request: Request) -> None:
        enforce(scope, f"ip:{client_ip(request)}", _limit())

    return Depends(_dep_ip)


LimitFn = Callable[[Request], None]
