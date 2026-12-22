"""Job-queue settings.

The values live in :class:`app.core.config.Settings` (same environment
variable names as before); this module keeps the small accessors the worker
code uses, applying the minimums and the auto queue mode.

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

from app.core.config import settings

QUEUES = ("ocr", "llm", "embed", "maintenance")


def _at_least(value: int, minimum: int) -> int:
    return max(minimum, int(value))


def worker_concurrency() -> int:
    return _at_least(settings.worker_concurrency, 1)


def worker_queues() -> list[str]:
    raw = settings.worker_queues or ""
    chosen = [q.strip() for q in raw.split(",") if q.strip()]
    return [q for q in chosen if q in QUEUES] or list(QUEUES)


def max_retries() -> int:
    return _at_least(settings.job_max_retries, 0)


def backoff_base() -> int:
    return _at_least(settings.job_backoff_base, 1)


def stuck_minutes() -> int:
    return _at_least(settings.stuck_job_minutes, 1)


def pregen_ahead() -> int:
    return _at_least(settings.summary_pregen_ahead, 0)


def queue_mode() -> str:
    mode = (settings.job_queue_mode or "").strip().lower()
    if mode in ("eager", "procrastinate"):
        return mode
    return "eager" if settings.database_url.startswith("sqlite") else "procrastinate"
