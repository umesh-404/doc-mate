"""Shared fixtures for the security test-suite (opt-in; nothing is autouse).

The full application (``app.main.app``) runs against either:

* an in-memory SQLite database (default; JSONB/Vector compiled to JSON/TEXT), or
* real Postgres + pgvector when ``TEST_DATABASE_URL`` is set. The schema is then
  built by ``alembic upgrade head`` once per session, so migration 0004 (enum
  values, hash-chain back-fill, append-only trigger) is exercised too. Between
  tests every table except the append-only ``audit_logs`` (and its
  ``audit_checkpoints``) is emptied; audit
  assertions therefore look only at rows written after the test started.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator

import pytest
from pgvector.sqlalchemy import Vector
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL")

# Jobs run in-process right after commit. JOB_QUEUE_MODE is read by the cached
# Settings, so it must be set before anything imports app.core.config.
os.environ.setdefault("JOB_QUEUE_MODE", "eager")


@compiles(JSONB, "sqlite")
def _jsonb_as_json(type_, compiler, **kw):  # pragma: no cover - DDL shim
    return "JSON"


@compiles(Vector, "sqlite")
def _vector_as_text(type_, compiler, **kw):  # pragma: no cover - DDL shim
    return "TEXT"


def is_postgres() -> bool:
    return bool(TEST_DATABASE_URL)


requires_postgres = pytest.mark.skipif(
    not TEST_DATABASE_URL, reason="needs TEST_DATABASE_URL (Postgres + pgvector)"
)


@pytest.fixture(scope="session")
def _pg_engine():
    if not TEST_DATABASE_URL:
        yield None
        return
    from alembic.config import Config

    from alembic import command

    engine = create_engine(TEST_DATABASE_URL, future=True)
    with engine.begin() as conn:
        # Drop everything the test role created on earlier runs. The vector
        # extension is provisioned by a superuser (it is not a trusted
        # extension), so it is left in place rather than recreated.
        conn.execute(text("DROP OWNED BY CURRENT_USER CASCADE"))
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    cfg = Config(os.path.join(here, "alembic.ini"))
    cfg.set_main_option("script_location", os.path.join(here, "alembic"))
    from app.core.config import settings

    old = settings.database_url
    settings.database_url = TEST_DATABASE_URL
    try:
        command.upgrade(cfg, "head")
    finally:
        settings.database_url = old
    yield engine
    engine.dispose()


@pytest.fixture()
def engine(_pg_engine):
    if _pg_engine is not None:
        with _pg_engine.begin() as conn:
            tables = conn.execute(
                text(
                    "SELECT tablename FROM pg_tables WHERE schemaname='public' "
                    "AND tablename NOT IN ('audit_logs', 'audit_checkpoints', 'alembic_version')"
                )
            ).scalars().all()
            if tables:
                conn.execute(text("TRUNCATE " + ", ".join(f'"{t}"' for t in tables) + " CASCADE"))
        yield _pg_engine
        return
    from app.db.base import Base

    eng = create_engine(
        "sqlite://",
        future=True,
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(eng)
    yield eng
    eng.dispose()


@pytest.fixture()
def session_factory(engine, monkeypatch):
    """Point the app's lazy engine/sessionmaker at the test database."""
    from app.db import session as db_session

    factory = sessionmaker(
        bind=engine, autoflush=False, expire_on_commit=False, future=True
    )
    monkeypatch.setattr(db_session, "_engine", engine)
    monkeypatch.setattr(db_session, "_SessionLocal", factory)
    return factory


@pytest.fixture()
def db(session_factory) -> Iterator:
    s = session_factory()
    _attach_default_facility(s)
    try:
        yield s
    finally:
        s.close()



DEFAULT_FACILITY_CODE = "TEST"


def default_facility(session):
    """The facility test users and patients belong to (created on first use).

    Patient access is scoped by facility (app.core.scoping), so the security
    suite runs every user and patient inside one hospital unless a test says
    otherwise.
    """
    from app.db.models import Facility

    with session.no_autoflush:
        facility = session.execute(
            select(Facility).where(Facility.code == DEFAULT_FACILITY_CODE)
        ).scalar_one_or_none()
    if facility is None:
        facility = next(
            (o for o in session.new if isinstance(o, Facility) and o.code == DEFAULT_FACILITY_CODE),
            None,
        )
    if facility is None:
        facility = Facility(id=uuid.uuid4(), name="Test Hospital", code=DEFAULT_FACILITY_CODE)
        session.add(facility)
    return facility


def _attach_default_facility(session) -> None:
    """Give patients inserted without a facility the default one."""
    from sqlalchemy import event

    from app.db.models import Patient

    @event.listens_for(session, "before_flush")
    def _fill(sess, _ctx, _instances):  # pragma: no cover - fixture plumbing
        pending = [o for o in sess.new if isinstance(o, Patient) and o.facility_id is None]
        if pending:
            facility = default_facility(sess)
            for p in pending:
                p.facility_id = facility.id


@pytest.fixture()
def audit_start(db) -> int:
    """Highest audit ``seq`` before the test ran."""
    from app.db.models import AuditLog

    return int(db.execute(select(func.coalesce(func.max(AuditLog.seq), 0))).scalar_one())


@pytest.fixture()
def security_settings(monkeypatch):
    """Deterministic security settings for a test."""
    from app.core import ratelimit
    from app.core.config import settings

    monkeypatch.setattr(settings, "environment", "test")
    monkeypatch.setattr(settings, "rate_limit_backend", "db")
    monkeypatch.setattr(settings, "rate_limit_login", "100/minute")
    monkeypatch.setattr(settings, "rate_limit_login_ip", "1000/minute")
    monkeypatch.setattr(settings, "rate_limit_refresh", "1000/minute")
    monkeypatch.setattr(settings, "rate_limit_mfa", "100/minute")
    monkeypatch.setattr(settings, "rate_limit_llm", "1000/minute")
    monkeypatch.setattr(settings, "rate_limit_lookup", "1000/minute")
    monkeypatch.setattr(settings, "mfa_required_roles", "admin")
    monkeypatch.setattr(settings, "cookie_secure", False)
    monkeypatch.setattr(settings, "clamav_host", None)
    monkeypatch.setattr(settings, "upload_scan", "auto")
    monkeypatch.setattr(settings, "consent_enforcement", "audit_only")
    ratelimit.reset_memory_limits()
    return settings


@pytest.fixture()
def client(session_factory, security_settings):
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app, raise_server_exceptions=False) as c:
        yield c


PASSWORD = "correct horse battery staple 42"


@pytest.fixture()
def make_user(db):
    from app.core.passwords import hash_password
    from app.db.models import StaffAssignment, User, UserRole

    def _make(
        role: str = "doctor",
        *,
        email: str | None = None,
        password: str = PASSWORD,
        assign_facility: bool = True,
        **fields,
    ):
        values = {
            "id": uuid.uuid4(),
            "email": email or f"{role}-{uuid.uuid4().hex[:8]}@hospital.test",
            "full_name": f"Test {role.title()}",
            "role": UserRole(role),
            "hashed_password": hash_password(password),
            "is_active": True,
            **fields,
        }
        user = User(**values)
        db.add(user)
        db.flush()
        if assign_facility:
            db.add(
                StaffAssignment(
                    user_id=user.id,
                    facility_id=default_facility(db).id,
                    role_context=role,
                )
            )
        db.commit()
        db.refresh(user)
        return user

    return _make


def csrf_headers(client) -> dict[str, str]:
    token = client.cookies.get("dm_csrf")
    return {"X-CSRF-Token": token} if token else {}


def login(client, email: str, password: str = PASSWORD, **extra):
    return client.post("/auth/login", json={"email": email, "password": password, **extra})


def bearer_for(user) -> dict[str, str]:
    """A session-less bearer token (the CLI/test path)."""
    from app.core.tokens import create_access_token

    return {"Authorization": f"Bearer {create_access_token(user_id=user.id, role=user.role.value)}"}
