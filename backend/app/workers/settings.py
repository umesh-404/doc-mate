"""Job-queue settings, read from the environment.

These live here (not in app.core.config) until they are folded into the
central Settings class:

WORKER_CONCURRENCY     jobs a worker process runs at once (default 2)
WORKER_QUEUES          comma-separated queues a worker consumes
                       (default: ocr,llm,embed,maintenance)
JOB_QUEUE_MODE         "procrastinate" (Postgres queue + worker process) or
                       "eager" (run jobs in-process right after commit; for
                       tests and SQLite). Default: eager on SQLite, else
                       procrastinate.
JOB_MAX_RETRIES        retries after the first attempt (default 3)
JOB_BACKOFF_BASE       exponential backoff base in seconds; retry n waits
                       base**n (default 4: 4s, 16s, 64s)
STUCK_JOB_MINUTES      a document "processing" this long with no live job is
                       re-queued by the reaper (default 15)
SUMMARY_PREGEN_AHEAD   summaries pre-generated for the next N waiting
                       patients of a department (default 3, 0 disables)
"""

from __future__ import annotations

import os

QUEUES = ("ocr", "llm", "embed", "maintenance")


def _int(name: str, default: int, minimum: int = 0) -> int:
    try:
        return max(minimum, int(os.environ.get(name, default)))
    except (TypeError, ValueError):
        return default


def worker_concurrency() -> int:
    return _int("WORKER_CONCURRENCY", 2, minimum=1)


def worker_queues() -> list[str]:
    raw = os.environ.get("WORKER_QUEUES", "")
    chosen = [q.strip() for q in raw.split(",") if q.strip()]
    return [q for q in chosen if q in QUEUES] or list(QUEUES)


def max_retries() -> int:
    return _int("JOB_MAX_RETRIES", 3)


def backoff_base() -> int:
    return _int("JOB_BACKOFF_BASE", 4, minimum=1)


def stuck_minutes() -> int:
    return _int("STUCK_JOB_MINUTES", 15, minimum=1)


def pregen_ahead() -> int:
    return _int("SUMMARY_PREGEN_AHEAD", 3)


def queue_mode() -> str:
    mode = os.environ.get("JOB_QUEUE_MODE", "").strip().lower()
    if mode in ("eager", "procrastinate"):
        return mode
    from app.core.config import settings

    return "eager" if settings.database_url.startswith("sqlite") else "procrastinate"
