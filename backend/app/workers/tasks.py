"""Durable background jobs (Procrastinate on Postgres).

Queues
------
``ocr``          document classification + extraction (``ingest_document``)
``embed``        chunking + embeddings for a document (``embed_document``), and
                 the re-embed job after an embedding model or width change
``llm``          patient summaries and queue pre-generation
``maintenance``  the periodic stuck-job reaper and the daily retention purge

Guarantees
----------
* **Transactional enqueue.** ``enqueue_*`` helpers defer on the caller's own
  SQLAlchemy connection, inside a savepoint, so the job row commits or rolls
  back with the document/visit row. Callers commit.
* **Idempotent.** Jobs are keyed by document or patient id. Ingestion upserts
  clinical items by natural key and rebuilds chunks (app.ingestion.pipeline),
  so a re-run never duplicates. A ``lock`` per document stops two jobs for the
  same document running at once; a ``queueing_lock`` collapses duplicate
  waiting jobs (ten clicks on "generate summary" queue one job).
* **Retries.** Exponential backoff (JOB_BACKOFF_BASE ** attempt seconds) for
  up to JOB_MAX_RETRIES retries. A document that fails its last attempt is
  marked ``failed`` with a coded reason: the dead-letter state the API shows.
* **Reaper.** Every 5 minutes the ``maintenance`` queue re-queues jobs whose
  worker stopped heart-beating, and re-queues (or dead-letters) documents left
  in ``processing``/``uploaded`` with no live job.

Eager mode (JOB_QUEUE_MODE=eager, default on SQLite) runs the same job bodies
in-process right after the caller's commit, so tests need no worker.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from datetime import date, datetime, timedelta, timezone
from typing import Any

from procrastinate import JobContext, RetryStrategy
from procrastinate.exceptions import AlreadyEnqueued
from sqlalchemy import event, select
from sqlalchemy.orm import Session

from app.db.models import Chunk, Department, Document, DocumentStatus, Patient
from app.db.session import get_sessionmaker
from app.ingestion import pipeline
from app.workers import settings as wsettings
from app.workers.queue_app import queue_app

logger = logging.getLogger("docmate.workers")

INGEST_TASK = "docmate.ingest_document"
EMBED_TASK = "docmate.embed_document"
SUMMARY_TASK = "docmate.generate_summary"
PREGEN_TASK = "docmate.pregenerate_department"
REAPER_TASK = "docmate.reap_stuck_jobs"
REEMBED_TASK = "docmate.reembed_chunks"
RETENTION_TASK = "docmate.retention_purge"
REEMBED_BATCH = 64


def _retry() -> RetryStrategy:
    return RetryStrategy(
        max_attempts=wsettings.max_retries(),
        exponential_wait=wsettings.backoff_base(),
    )


# Session factory used by job bodies. Tests point this at their own engine.
_session_factory: Callable[[], Session] | None = None


def set_session_factory(factory: Callable[[], Session] | None) -> None:
    global _session_factory
    _session_factory = factory


def _new_session() -> Session:
    return (_session_factory or get_sessionmaker())()


# ---------------------------------------------------------------------------
# Job bodies (plain functions; the tasks below and eager mode call these)
# ---------------------------------------------------------------------------
def run_ingest(document_id: uuid.UUID, *, attempt: int = 0, final: bool = True) -> str:
    """Extract one document. Returns the resulting document status.

    Raises on a retryable failure when ``final`` is False so the queue retries;
    on the final attempt (or a permanent error) the document is dead-lettered.
    """
    db = _new_session()
    try:
        document = db.get(Document, document_id)
        if document is None:
            logger.warning("ingest skipped: document id=%s not found", document_id)
            return "missing"
        if document.status == DocumentStatus.verified:
            # Never re-open a document a human already signed off, unless the
            # re-process endpoint reset it first.
            return document.status.value
        document.status = DocumentStatus.processing
        document.processing_started_at = datetime.now(timezone.utc)
        document.processing_attempts = attempt + 1
        db.commit()

        try:
            count = pipeline.extract_document(db, document)
            document.status = DocumentStatus.extracted
            document.error_reason = None
            document.processed_at = datetime.now(timezone.utc)
            enqueue_embedding(db, document.id)
            db.commit()
            logger.info("extracted document id=%s items=%d attempt=%d", document_id, count, attempt + 1)
            return document.status.value
        except Exception as exc:
            db.rollback()
            document = db.get(Document, document_id)
            permanent = isinstance(exc, pipeline.PermanentIngestionError)
            document.error_reason = pipeline.safe_error_reason(exc)
            if final or permanent:
                document.status = DocumentStatus.failed
                db.commit()
                logger.warning(
                    "ingest dead-lettered document id=%s error_type=%s attempts=%d",
                    document_id, type(exc).__name__, attempt + 1,
                )
                return document.status.value
            db.commit()
            logger.info(
                "ingest will retry document id=%s error_type=%s attempt=%d",
                document_id, type(exc).__name__, attempt + 1,
            )
            raise
    finally:
        db.close()


def run_embed(document_id: uuid.UUID) -> int:
    db = _new_session()
    try:
        document = db.get(Document, document_id)
        if document is None or document.status not in (
            DocumentStatus.extracted,
            DocumentStatus.verified,
        ):
            return 0
        count = pipeline.index_document_chunks(db, document)
        db.commit()
        logger.info("indexed document id=%s chunks=%d", document_id, count)
        return count
    finally:
        db.close()


def run_reembed(*, all_chunks: bool = False, batch_size: int = REEMBED_BATCH, max_batches: int | None = None) -> int:
    """(Re-)embed chunks in batches; returns how many were written.

    Default: chunks whose embedding is NULL (after migration 0007 changed the
    width, or an embedding call that never ran). ``all_chunks`` re-embeds
    every chunk, for a model change at the same width. Each batch commits on
    its own, so the job is safe to stop and run again.
    """
    from app.llm import service as llm

    db = _new_session()
    done = 0
    batches = 0
    last_id: uuid.UUID | None = None
    try:
        while max_batches is None or batches < max_batches:
            stmt = select(Chunk).order_by(Chunk.id).limit(batch_size)
            if not all_chunks:
                stmt = stmt.where(Chunk.embedding.is_(None))
            if last_id is not None:
                stmt = stmt.where(Chunk.id > last_id)
            chunks = list(db.execute(stmt).scalars())
            if not chunks:
                break
            vectors = llm.embed([c.text for c in chunks])
            for chunk, vector in zip(chunks, vectors, strict=True):
                chunk.embedding = vector
            db.commit()
            done += len(chunks)
            batches += 1
            last_id = chunks[-1].id
            logger.info("re-embedded chunks=%d total=%d", len(chunks), done)
        return done
    finally:
        db.close()


def run_summary(patient_id: uuid.UUID, language: str | None = None) -> uuid.UUID | None:
    from app.rag.summary import generate_patient_summary

    db = _new_session()
    try:
        summary = generate_patient_summary(db, patient_id, language)
        return summary.id if summary else None
    finally:
        db.close()


def run_pregenerate(department_id: uuid.UUID, day: date | None = None) -> int:
    """Queue summaries for the next N waiting patients that lack a fresh one."""
    from app.opd.queue import department_today, next_waiting_patient_ids
    from app.rag.summary import summary_is_stale

    n = wsettings.pregen_ahead()
    if n <= 0:
        return 0
    db = _new_session()
    try:
        dept = db.get(Department, department_id)
        if dept is None:
            return 0
        day = day or department_today(db, dept)
        queued = 0
        for patient_id in next_waiting_patient_ids(db, department_id, day, n):
            if summary_is_stale(db, patient_id):
                patient = db.get(Patient, patient_id)
                if enqueue_summary(db, patient_id, patient.preferred_language if patient else None):
                    queued += 1
        db.commit()
        return queued
    finally:
        db.close()


# ---------------------------------------------------------------------------
# Procrastinate tasks
# ---------------------------------------------------------------------------
def _is_final(context: JobContext, exc: BaseException) -> bool:
    strategy = context.task.retry_strategy if context.task else None
    if strategy is None:
        return True
    return strategy.get_retry_decision(exception=exc, job=context.job) is None


@queue_app.task(name=INGEST_TASK, queue="ocr", retry=_retry(), pass_context=True)
def ingest_document_task(context: JobContext, document_id: str) -> str:
    attempt = context.job.attempts
    try:
        return run_ingest(uuid.UUID(document_id), attempt=attempt, final=False)
    except Exception as exc:
        if _is_final(context, exc):
            # Last attempt: dead-letter the document instead of raising.
            return run_ingest_dead_letter(uuid.UUID(document_id), exc)
        raise


def run_ingest_dead_letter(document_id: uuid.UUID, exc: BaseException) -> str:
    db = _new_session()
    try:
        document = db.get(Document, document_id)
        if document is None:
            return "missing"
        document.status = DocumentStatus.failed
        document.error_reason = pipeline.safe_error_reason(exc)
        db.commit()
        logger.warning("ingest dead-lettered document id=%s error_type=%s", document_id, type(exc).__name__)
        return document.status.value
    finally:
        db.close()


@queue_app.task(name=EMBED_TASK, queue="embed", retry=_retry())
def embed_document_task(document_id: str) -> int:
    return run_embed(uuid.UUID(document_id))


@queue_app.task(name=REEMBED_TASK, queue="embed", retry=_retry(), queueing_lock="reembed")
def reembed_chunks_task(all_chunks: bool = False) -> int:
    return run_reembed(all_chunks=all_chunks)


@queue_app.task(name=SUMMARY_TASK, queue="llm", retry=_retry())
def generate_summary_task(patient_id: str, language: str | None = None) -> str | None:
    result = run_summary(uuid.UUID(patient_id), language)
    return str(result) if result else None


@queue_app.task(name=PREGEN_TASK, queue="llm", retry=1)
def pregenerate_department_task(department_id: str, day: str | None = None) -> int:
    return run_pregenerate(uuid.UUID(department_id), date.fromisoformat(day) if day else None)


@queue_app.periodic(cron="*/5 * * * *", periodic_id="reaper")
@queue_app.task(name=REAPER_TASK, queue="maintenance", queueing_lock="reaper", pass_context=True)
async def reap_stuck_jobs_task(context: JobContext, timestamp: int) -> dict:
    """Recover from killed workers and lost jobs (see module docstring)."""
    app = context.app
    retried = 0
    for job in await app.job_manager.get_stalled_jobs():
        await app.job_manager.retry_job(job)
        retried += 1

    live: set[str] = set()
    for status in ("todo", "doing"):
        for job in await app.job_manager.list_jobs_async(task=INGEST_TASK, status=status):
            if job.lock:
                live.add(job.lock)

    from asgiref.sync import sync_to_async

    requeued, dead = await sync_to_async(reap_documents, thread_sensitive=False)(live)
    return {"stalled_retried": retried, "documents_requeued": requeued, "documents_failed": dead}


@queue_app.periodic(cron="17 2 * * *", periodic_id="prune_jobs")
@queue_app.task(name="docmate.prune_finished_jobs", queue="maintenance", queueing_lock="prune_jobs", pass_context=True)
async def prune_finished_jobs_task(context: JobContext, timestamp: int) -> None:
    """Nightly: drop succeeded job rows older than 7 days (failed rows stay
    for inspection; the document row carries the dead-letter state anyway)."""
    await context.app.job_manager.delete_old_jobs(nb_hours=24 * 7)


def reap_documents(live_locks: set[str] | None = None) -> tuple[int, int]:
    """Re-queue documents stuck in processing/uploaded with no live job.

    Documents that already used every attempt are dead-lettered instead.
    """
    cutoff = datetime.now(timezone.utc) - timedelta(minutes=wsettings.stuck_minutes())
    max_runs = wsettings.max_retries() + 1
    db = _new_session()
    try:
        candidates = list(
            db.execute(
                select(Document).where(
                    Document.status.in_([DocumentStatus.processing, DocumentStatus.uploaded]),
                    Document.updated_at < cutoff,
                )
            ).scalars()
        )
        if not candidates:
            return 0, 0
        live = live_locks or set()
        requeued = dead = 0
        for doc in candidates:
            if _document_lock(doc.id) in live:
                continue
            if (doc.processing_attempts or 0) >= max_runs:
                doc.status = DocumentStatus.failed
                doc.error_reason = "StuckJob: processing did not finish"
                dead += 1
            else:
                enqueue_ingestion(db, doc.id)
                requeued += 1
        db.commit()
        if requeued or dead:
            logger.info("reaper requeued=%d dead_lettered=%d", requeued, dead)
        return requeued, dead
    finally:
        db.close()


def run_retention_pass(*, dry_run: bool = False) -> dict:
    """Retention purge (app.governance.retention): expired restricted records
    with their files, and audit rows past retention behind checkpoints."""
    from app.governance.retention import run_retention

    db = _new_session()
    try:
        report = run_retention(db, dry_run=dry_run)
        logger.info(
            "retention patients_purged=%d files=%d audit_rows=%d failed=%d",
            report["patients_purged"], report["files_deleted"],
            report["audit_rows_purged"], report["patients_failed"],
        )
        return report
    finally:
        db.close()


# Daily at 02:17 (worker time zone; UTC in the containers), off-peak for OPDs.
@queue_app.periodic(cron="17 2 * * *", periodic_id="retention")
@queue_app.task(name=RETENTION_TASK, queue="maintenance", queueing_lock="retention")
def retention_purge_task(timestamp: int) -> dict:
    return run_retention_pass()


# ---------------------------------------------------------------------------
# Enqueue helpers (called inside the caller's transaction; caller commits)
# ---------------------------------------------------------------------------
def _document_lock(document_id: uuid.UUID) -> str:
    return f"document:{document_id}"


def _eager_after_commit(db: Session, fn: Callable[[], Any]) -> None:
    """Run ``fn`` once the caller's transaction commits (eager mode)."""
    pending: list[Callable[[], Any]] = db.info.setdefault("platform_eager_jobs", [])
    pending.append(fn)
    if db.info.get("platform_eager_hooked"):
        return
    db.info["platform_eager_hooked"] = True

    @event.listens_for(db, "after_commit")
    def _run(session: Session) -> None:  # pragma: no cover - exercised in tests
        jobs = list(session.info.get("platform_eager_jobs", []))
        session.info["platform_eager_jobs"] = []
        for job in jobs:
            try:
                job()
            except Exception:
                logger.exception("eager job failed")

    @event.listens_for(db, "after_rollback")
    def _drop(session: Session) -> None:  # pragma: no cover
        session.info["platform_eager_jobs"] = []


def _defer(db: Session, task: Any, *, lock: str | None, queueing_lock: str | None, **kwargs: Any) -> int | None:
    """Defer ``task`` on the session's own connection. Returns the job id, or
    None when an identical job is already waiting (queueing lock)."""
    try:
        with db.begin_nested():
            # Asking the session for its connection inside the nested block
            # makes SQLAlchemy emit the SAVEPOINT now (it is lazy otherwise,
            # and the raw-connection INSERT below would bypass it).
            raw = db.connection().connection.dbapi_connection
            return task.configure(
                connection=raw, lock=lock, queueing_lock=queueing_lock
            ).defer(**kwargs)
    except AlreadyEnqueued:
        return None


def enqueue_ingestion(db: Session, document_id: uuid.UUID) -> int | None:
    """Queue extraction of a document in the caller's transaction."""
    if wsettings.queue_mode() == "eager":
        _eager_after_commit(db, lambda: _eager_ingest(document_id))
        return None
    job_id = _defer(
        db,
        ingest_document_task,
        lock=_document_lock(document_id),
        queueing_lock=f"ingest:{document_id}",
        document_id=str(document_id),
    )
    if job_id is not None:
        doc = db.get(Document, document_id)
        if doc is not None:
            doc.last_job_id = job_id
    return job_id


def _eager_ingest(document_id: uuid.UUID) -> None:
    status = run_ingest(document_id, attempt=0, final=True)
    if status == DocumentStatus.extracted.value:
        run_embed(document_id)


def enqueue_embedding(db: Session, document_id: uuid.UUID) -> int | None:
    if wsettings.queue_mode() == "eager":
        return None  # eager ingest embeds inline
    return _defer(
        db,
        embed_document_task,
        lock=_document_lock(document_id),
        queueing_lock=f"embed:{document_id}",
        document_id=str(document_id),
    )


def enqueue_summary(db: Session, patient_id: uuid.UUID, language: str | None = None) -> bool:
    """Queue one summary generation; duplicates while one waits collapse."""
    if wsettings.queue_mode() == "eager":
        _eager_after_commit(db, lambda: run_summary(patient_id, language))
        return True
    job_id = _defer(
        db,
        generate_summary_task,
        lock=f"summary:{patient_id}",
        queueing_lock=f"summary:{patient_id}",
        patient_id=str(patient_id),
        language=language,
    )
    return job_id is not None


def enqueue_pregeneration(db: Session, department_id: uuid.UUID, day: date | None = None) -> None:
    """Ask for the next N patients' summaries to be prepared before they are called."""
    if wsettings.pregen_ahead() <= 0:
        return
    if wsettings.queue_mode() == "eager":
        _eager_after_commit(db, lambda: run_pregenerate(department_id, day))
        return
    _defer(
        db,
        pregenerate_department_task,
        lock=f"pregen:{department_id}",
        queueing_lock=f"pregen:{department_id}",
        department_id=str(department_id),
        day=day.isoformat() if day else None,
    )


def enqueue_reembed(db: Session, *, all_chunks: bool = False) -> int | None:
    """Queue the re-embed job (eager mode runs it after commit)."""
    if wsettings.queue_mode() == "eager":
        _eager_after_commit(db, lambda: run_reembed(all_chunks=all_chunks))
        return None
    return _defer(db, reembed_chunks_task, lock="reembed", queueing_lock="reembed", all_chunks=all_chunks)
