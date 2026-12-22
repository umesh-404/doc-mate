"""Race-safe sequence allocation (OPD tokens, generated UHIDs).

Each counter is a single row incremented with one atomic statement::

    INSERT INTO token_counters (department_id, counter_date, last_value)
    VALUES (:d, :day, 1)
    ON CONFLICT (department_id, counter_date)
    DO UPDATE SET last_value = token_counters.last_value + 1
    RETURNING last_value

On Postgres the conflicting UPDATE takes the row lock, so concurrent
transactions queue behind each other and each receives a distinct value; the
lock is held until the caller's transaction commits, so a rolled-back visit
also rolls back its token (no gaps from failures, no duplicates). SQLite (the
test harness) supports the same statement. ``uq_visits_department_day_token``
is the database backstop.
"""

from __future__ import annotations

import uuid
from datetime import date
from typing import Any

from sqlalchemy.orm import Session

from app.db.models import FacilityCounter, TokenCounter


def _insert_for(db: Session):
    dialect = db.get_bind().dialect.name
    if dialect == "postgresql":
        from sqlalchemy.dialects.postgresql import insert
    elif dialect == "sqlite":
        from sqlalchemy.dialects.sqlite import insert
    else:  # pragma: no cover - only Postgres and SQLite are supported
        raise RuntimeError(f"unsupported dialect for counters: {dialect}")
    return insert


def _increment(db: Session, model: Any, keys: dict[str, Any]) -> int:
    insert = _insert_for(db)
    stmt = (
        insert(model)
        .values(**keys, last_value=1)
        .on_conflict_do_update(
            index_elements=list(keys),
            set_={"last_value": model.last_value + 1},
        )
        .returning(model.last_value)
    )
    return int(db.execute(stmt).scalar_one())


def next_token_number(db: Session, department_id: uuid.UUID, day: date) -> int:
    """Allocate the next token number for a department on ``day``."""
    return _increment(
        db, TokenCounter, {"department_id": department_id, "counter_date": day}
    )


def next_facility_sequence(db: Session, facility_id: uuid.UUID, name: str) -> int:
    """Allocate the next value of a named per-facility sequence."""
    return _increment(db, FacilityCounter, {"facility_id": facility_id, "name": name})
