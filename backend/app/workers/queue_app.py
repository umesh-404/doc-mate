"""The Procrastinate application (Postgres-backed job queue).

The API process only *defers* jobs, always on the request's own database
connection so the job row commits or rolls back with the document row. It
never opens a pool. The worker process (``python -m app.worker``) opens an
async psycopg pool and runs the tasks in ``app.workers.tasks``.

The schema is managed by Alembic: Procrastinate ships its migrations as an
Alembic branch (``procrastinate.contrib.alembic:versions``) that
``alembic upgrade head`` applies through migration 0005's dependency.
"""

from __future__ import annotations

import procrastinate

from app.core.config import settings
from app.workers.settings import worker_concurrency


def conninfo() -> str:
    """libpq connection string from DATABASE_URL (drops the SQLAlchemy driver)."""
    url = settings.database_url
    for prefix in ("postgresql+psycopg://", "postgresql+psycopg2://", "postgres://"):
        if url.startswith(prefix):
            return "postgresql://" + url[len(prefix) :]
    return url


def _connector() -> procrastinate.PsycopgConnector:
    # Pool size: one connection per concurrent job plus listen/notify and the
    # heartbeat (Procrastinate guidance: concurrency + 1, kept a little higher).
    return procrastinate.PsycopgConnector(
        conninfo=conninfo(),
        min_size=1,
        max_size=worker_concurrency() + 2,
    )


queue_app = procrastinate.App(
    connector=_connector(),
    import_paths=["app.workers.tasks"],
)
