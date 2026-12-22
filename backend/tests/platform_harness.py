"""Shared harness for the platform tests (hospital model, visits, jobs).

By default the tests run on an in-memory SQLite database built from the ORM
metadata. Set ``PLATFORM_TEST_DATABASE_URL`` to a Postgres URL (with pgvector
available) to run the same tests against a real database: the schema is then
built with ``alembic upgrade head`` once per session and the tables are
truncated between tests.

Jobs run in eager mode (in-process, right after commit). Procrastinate itself
is exercised in tests/test_platform_postgres.py.
"""

from __future__ import annotations

import os
import subprocess
import sys
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pgvector.sqlalchemy import Vector
from sqlalchemy import create_engine, event, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

os.environ.setdefault("JOB_QUEUE_MODE", "eager")

from app.core.config import settings as _settings  # noqa: E402
from app.core.security import get_current_user  # noqa: E402
from app.db.base import Base  # noqa: E402
from app.db.models import (  # noqa: E402
    Department,
    Facility,
    StaffAssignment,
    User,
    UserRole,
)
from app.db.session import get_db  # noqa: E402

# Settings may have been built before the setdefault above (another module
# imported app.core.config first); make the eager default stick either way.
if not _settings.job_queue_mode:
    _settings.job_queue_mode = "eager"

BACKEND = Path(__file__).resolve().parents[1]
PG_URL = os.environ.get("PLATFORM_TEST_DATABASE_URL")


@compiles(JSONB, "sqlite")
def _jsonb_as_json(type_, compiler, **kw):  # pragma: no cover - DDL shim
    return "JSON"


@compiles(Vector, "sqlite")
def _vector_as_text(type_, compiler, **kw):  # pragma: no cover - DDL shim
    return "TEXT"


_pg_engine = None


def _postgres_engine():
    """Migrate the Postgres test database once, then reuse the engine."""
    global _pg_engine
    if _pg_engine is None:
        env = {**os.environ, "DATABASE_URL": PG_URL}
        subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", "head"],
            cwd=BACKEND,
            env=env,
            check=True,
            capture_output=True,
        )
        _pg_engine = create_engine(PG_URL, future=True, pool_size=40, max_overflow=10)
    return _pg_engine


def _truncate(engine) -> None:
    # audit_logs is append-only (a trigger refuses TRUNCATE), like in the
    # security suite; tests only look at rows they wrote themselves.
    names = [
        t.name for t in Base.metadata.sorted_tables if t.name not in ("audit_logs", "audit_checkpoints")
    ]
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE " + ", ".join(names) + " CASCADE"))
        conn.execute(
            text(
                "TRUNCATE procrastinate_jobs, procrastinate_events, "
                "procrastinate_periodic_defers, procrastinate_workers CASCADE"
            )
        )


@pytest.fixture()
def engine():
    if PG_URL:
        eng = _postgres_engine()
        _truncate(eng)
        yield eng
        return
    eng = create_engine(
        "sqlite://",
        future=True,
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    @event.listens_for(eng, "connect")
    def _fk_on(dbapi_conn, _):  # pragma: no cover - sqlite pragma
        dbapi_conn.execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(eng)
    yield eng
    eng.dispose()


@pytest.fixture()
def SessionLocal(engine):
    factory = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False, future=True)
    from app.workers import tasks

    tasks.set_session_factory(factory)
    yield factory
    tasks.set_session_factory(None)


@pytest.fixture()
def db(SessionLocal) -> Iterator[Session]:
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


class Actor:
    """Mutable "who is logged in" for the test client."""

    def __init__(self) -> None:
        self.user: User | None = None


@pytest.fixture()
def actor() -> Actor:
    return Actor()


@pytest.fixture()
def storage(monkeypatch) -> dict[str, bytes]:
    """In-memory object storage for uploads and ingestion."""
    blobs: dict[str, bytes] = {}

    def _put(key, data, content_type=None):
        blobs[key] = data

    def _get(key):
        return blobs[key]

    monkeypatch.setattr("app.api.documents.put_object", _put)
    monkeypatch.setattr("app.ingestion.pipeline.get_object", _get)
    return blobs


@pytest.fixture()
def client(SessionLocal, actor, storage) -> Iterator[TestClient]:
    from app.main import app

    def _db():
        session = SessionLocal()
        try:
            yield session
        finally:
            session.close()

    def _user():
        if actor.user is None:
            from fastapi import HTTPException

            raise HTTPException(status_code=401, detail="Not authenticated")
        return actor.user

    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[get_current_user] = _user
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# Builders
# ---------------------------------------------------------------------------
def make_user(db: Session, role: str, email: str | None = None) -> User:
    # ``admin`` arrives with the security work; until then store the role
    # string through the enum when it exists.
    role_value = UserRole(role) if role in UserRole.__members__ else role
    user = User(
        email=email or f"{role}-{uuid.uuid4().hex[:8]}@example.test",
        full_name=f"{role.title()} User",
        hashed_password="x",
        role=role_value,
        is_active=True,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


class FakeAdmin:
    """Stand-in principal with role ``admin`` (the enum gains it in 0004)."""

    def __init__(self, user: User) -> None:
        self._user = user
        self.role = "admin"

    def __getattr__(self, name):
        return getattr(self._user, name)


def make_facility(db: Session, code: str = "GGH", name: str = "Govt General Hospital") -> Facility:
    facility = Facility(name=name, code=code)
    db.add(facility)
    db.commit()
    db.refresh(facility)
    return facility


def make_department(db: Session, facility: Facility, code: str = "MED", name: str = "General Medicine") -> Department:
    dept = Department(facility_id=facility.id, name=name, code=code, token_prefix=code)
    db.add(dept)
    db.commit()
    db.refresh(dept)
    return dept


def assign(db: Session, user: User, facility: Facility, role: str, department: Department | None = None) -> StaffAssignment:
    row = StaffAssignment(
        user_id=user.id,
        facility_id=facility.id,
        department_id=department.id if department else None,
        role_context=role,
    )
    db.add(row)
    db.commit()
    return row
