"""Worker process entrypoint: ``python -m app.worker``.

Runs the Procrastinate worker for the document pipeline and summaries.

Settings (app.core.config): WORKER_CONCURRENCY (default 2), WORKER_QUEUES (default
``ocr,llm,embed,maintenance``) and the rest in app.workers.settings. The
schema must already be migrated (``alembic upgrade head``).

SIGTERM/SIGINT stop the worker gracefully: running jobs finish first. A
second signal exits immediately; the reaper then re-queues anything left in
``doing`` once the dead worker's heartbeat expires.

Tracing (app.core.telemetry) is on when OTEL_EXPORTER_OTLP_ENDPOINT is set.
"""

from __future__ import annotations

import asyncio
import logging

from app.workers import settings as wsettings


def main() -> None:
    # The same redacting JSON logs as the API (with trace ids when tracing).
    from app.core.logging import configure_logging
    from app.core.telemetry import job_span_middleware, setup_tracing

    configure_logging()
    tracing = setup_tracing(service_name="docmate-worker")
    from app.workers import tasks  # noqa: F401 - registers the tasks
    from app.workers.queue_app import queue_app

    queues = wsettings.worker_queues()
    concurrency = wsettings.worker_concurrency()
    logging.getLogger("docmate.worker").info(
        "starting worker queues=%s concurrency=%d", ",".join(queues), concurrency
    )

    async def _run() -> None:
        async with queue_app.open_async():
            await queue_app.run_worker_async(
                queues=queues,
                concurrency=concurrency,
                name="docmate-worker",
                # Keep finished job rows for visibility; the nightly
                # prune_finished_jobs task removes succeeded ones after 7 days.
                delete_jobs="never",
                # One span per job (Procrastinate has no official
                # OpenTelemetry instrumentation; this is its middleware hook).
                worker_middleware=[job_span_middleware] if tracing else None,
            )

    asyncio.run(_run())


if __name__ == "__main__":
    main()
