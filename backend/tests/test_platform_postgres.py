"""Postgres-only platform tests: race-safe token allocation and the real
Procrastinate queue (transactional enqueue, queueing locks, worker run,
retries with dead-lettering, the reaper, summary pre-generation).

Run with a disposable database (it is migrated and truncated)::

    PLATFORM_TEST_DATABASE_URL=postgresql+psycopg://u:p@host:port/db \\
    DATABASE_URL=$PLATFORM_TEST_DATABASE_URL pytest tests/test_platform_postgres.py

Skipped otherwise.
"""

from __future__ import annotations

import asyncio
import io
import os
import threading
import uuid

import pytest
from procrastinate import RetryStrategy
from sqlalchemy import func, select, text

from tests.platform_harness import (  # noqa: F401 - fixtures
    PG_URL,
    SessionLocal,
    actor,
    assign,
    client,
    db,
    engine,
    make_department,
    make_facility,
    make_user,
    storage,
)

pytestmark = pytest.mark.skipif(
    not PG_URL or os.environ.get("DATABASE_URL") != PG_URL,
    reason="needs PLATFORM_TEST_DATABASE_URL (and DATABASE_URL set to the same URL)",
)

from app.db.models import Document, DocumentStatus, Patient, Summary, Visit  # noqa: E402
from app.ingestion import pipeline  # noqa: E402
from app.opd.counters import next_token_number  # noqa: E402
from app.opd.visits import NewVisit, create_visit  # noqa: E402
from app.workers import tasks  # noqa: E402
from app.workers.queue_app import queue_app  # noqa: E402


@pytest.fixture()
def queue_mode(monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "job_queue_mode", "procrastinate")


def run_worker(queues=("ocr", "embed", "llm", "maintenance"), rounds: int = 5) -> None:
    """Drain the queues in-process (worker exits when nothing is runnable)."""

    async def _run():
        async with queue_app.open_async():
            for _ in range(rounds):
                await queue_app.run_worker_async(
                    queues=list(queues), wait=False, install_signal_handlers=False,
                    concurrency=2, listen_notify=False,
                )

    asyncio.run(_run())


def jobs(db, **where) -> list[dict]:
    clause = " AND ".join(f"{k} = :{k}" for k in where) or "true"
    rows = db.execute(text(f"SELECT * FROM procrastinate_jobs WHERE {clause} ORDER BY id"), where)
    return [dict(r._mapping) for r in rows]


@pytest.fixture()
def hospital(db, client, actor):
    fac = make_facility(db)
    dept = make_department(db, fac)
    rec = make_user(db, "reception")
    assign(db, rec, fac, "reception")
    actor.user = rec
    return fac, dept, rec


# ---------------------------------------------------------------------------
# Token allocation under real concurrency
# ---------------------------------------------------------------------------
def test_concurrent_token_allocation_has_no_duplicates_or_gaps(SessionLocal, db, hospital, client):
    fac, dept, rec = hospital
    n = 24
    patient_ids = [client.post("/patients", json={"full_name": f"P{i}"}).json()["id"] for i in range(n)]
    barrier = threading.Barrier(n)
    results: list[str] = []
    errors: list[BaseException] = []

    def register(pid: str) -> None:
        s = SessionLocal()
        try:
            patient = s.get(Patient, uuid.UUID(pid))
            department = s.get(type(dept), dept.id)
            barrier.wait()
            visit = create_visit(s, NewVisit(patient=patient, department=department))
            s.commit()
            results.append(visit.token_label)
        except Exception as exc:  # noqa: BLE001 - collected and reported by the main thread
            errors.append(exc)
        finally:
            s.close()

    threads = [threading.Thread(target=register, args=(pid,)) for pid in patient_ids]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors, errors
    numbers = sorted(
        db.execute(select(Visit.token_number).where(Visit.department_id == dept.id)).scalars()
    )
    assert numbers == list(range(1, n + 1))
    assert len(set(results)) == n


def test_rolled_back_registration_releases_its_token(SessionLocal, db, hospital):
    fac, dept, _ = hospital
    s = SessionLocal()
    from datetime import date

    assert next_token_number(s, dept.id, date.today()) == 1
    s.rollback()
    s.close()
    s = SessionLocal()
    assert next_token_number(s, dept.id, date.today()) == 1
    s.commit()
    s.close()


# ---------------------------------------------------------------------------
# Procrastinate: transactional enqueue, locks, worker
# ---------------------------------------------------------------------------
def _document(db, patient_id) -> Document:
    doc = Document(patient_id=patient_id, filename="rx.png", content_type="image/png", storage_key="k1")
    db.add(doc)
    db.flush()
    return doc


def test_enqueue_is_transactional(queue_mode, db, hospital, client):
    pid = uuid.UUID(client.post("/patients", json={"full_name": "T"}).json()["id"])
    doc = _document(db, pid)
    assert tasks.enqueue_ingestion(db, doc.id) is not None
    db.rollback()
    assert jobs(db) == []
    assert db.get(Document, doc.id) is None

    doc = _document(db, pid)
    job_id = tasks.enqueue_ingestion(db, doc.id)
    db.commit()
    rows = jobs(db)
    assert [r["id"] for r in rows] == [job_id]
    assert rows[0]["task_name"] == tasks.INGEST_TASK and rows[0]["queue_name"] == "ocr"
    assert rows[0]["lock"] == f"document:{doc.id}"
    assert db.get(Document, doc.id).last_job_id == job_id


def test_queueing_lock_collapses_repeat_requests(queue_mode, db, hospital, client, actor):
    pid = client.post("/patients", json={"full_name": "Repeat Clicker"}).json()["id"]
    # Summary generation is doctor-only (summary.generate).
    fac = hospital[0]
    doctor = make_user(db, "doctor")
    assign(db, doctor, fac, "doctor")
    actor.user = doctor
    for _ in range(10):
        assert client.post(f"/patients/{pid}/summary").status_code == 202
    todo = jobs(db, task_name=tasks.SUMMARY_TASK, status="todo")
    assert len(todo) == 1 and todo[0]["queue_name"] == "llm"


def test_worker_runs_upload_through_ocr_and_embed(queue_mode, db, hospital, client, storage):
    pid = client.post("/patients", json={"full_name": "Worker Path"}).json()["id"]
    files = {"file": ("rx_amlodipine.png", io.BytesIO(b"img"), "image/png")}
    doc_id = client.post("/documents", data={"patient_id": pid, "doc_type": "prescription"}, files=files).json()["id"]
    db.expire_all()
    assert db.get(Document, uuid.UUID(doc_id)).status == DocumentStatus.uploaded
    assert len(jobs(db, status="todo")) == 1

    run_worker()
    db.expire_all()
    doc = db.get(Document, uuid.UUID(doc_id))
    assert doc.status == DocumentStatus.extracted and doc.processing_attempts == 1
    done = {r["task_name"]: r["status"] for r in jobs(db) if r["queue_name"] != "maintenance"}
    assert done == {tasks.INGEST_TASK: "succeeded", tasks.EMBED_TASK: "succeeded"}
    chunk_count = db.execute(text("SELECT count(*) FROM chunks WHERE document_id = :d"), {"d": doc.id}).scalar()
    assert chunk_count > 0


def test_retries_with_backoff_then_dead_letter(queue_mode, db, hospital, client, storage, monkeypatch):
    calls = {"n": 0}

    def flaky(*a, **k):
        calls["n"] += 1
        raise ConnectionError("provider down")

    monkeypatch.setattr(pipeline.llm, "extract_document", flaky)
    monkeypatch.setattr(tasks.ingest_document_task, "retry_strategy", RetryStrategy(max_attempts=2, wait=0))
    pid = client.post("/patients", json={"full_name": "Flaky"}).json()["id"]
    files = {"file": ("rx.png", io.BytesIO(b"img"), "image/png")}
    doc_id = client.post("/documents", data={"patient_id": pid}, files=files).json()["id"]

    run_worker(queues=("ocr",), rounds=6)
    db.expire_all()
    doc = db.get(Document, uuid.UUID(doc_id))
    assert calls["n"] == 3  # first run + 2 retries
    assert doc.status == DocumentStatus.failed and doc.processing_attempts == 3
    assert doc.error_reason == "ConnectionError: processing failed"
    (job,) = jobs(db, task_name=tasks.INGEST_TASK)
    # The job itself ends "succeeded": the dead letter lives on the document.
    assert job["status"] == "succeeded"
    retries = db.execute(
        text("SELECT count(*) FROM procrastinate_events WHERE job_id = :j AND type = 'deferred_for_retry'"),
        {"j": job["id"]},
    ).scalar()
    assert retries == 2
    assert client.get("/jobs/documents").json()["total"] == 1


def test_retry_then_success(queue_mode, db, hospital, client, storage, monkeypatch):
    real = pipeline.llm.extract_document
    calls = {"n": 0}

    def once_then_ok(*a, **k):
        calls["n"] += 1
        if calls["n"] == 1:
            raise TimeoutError()
        return real(*a, **k)

    monkeypatch.setattr(pipeline.llm, "extract_document", once_then_ok)
    monkeypatch.setattr(tasks.ingest_document_task, "retry_strategy", RetryStrategy(max_attempts=3, wait=0))
    pid = client.post("/patients", json={"full_name": "Second Time Lucky"}).json()["id"]
    files = {"file": ("rx.png", io.BytesIO(b"img"), "image/png")}
    doc_id = client.post("/documents", data={"patient_id": pid}, files=files).json()["id"]
    run_worker(rounds=6)
    db.expire_all()
    doc = db.get(Document, uuid.UUID(doc_id))
    assert doc.status == DocumentStatus.extracted and doc.processing_attempts == 2
    assert doc.error_reason is None
    n_items = db.execute(text("SELECT count(*) FROM clinical_items WHERE source_document_id=:d"), {"d": doc.id}).scalar()
    # Re-running the job via re-process does not duplicate anything.
    client.post(f"/documents/{doc_id}/reprocess")
    run_worker(rounds=3)
    again = db.execute(text("SELECT count(*) FROM clinical_items WHERE source_document_id=:d"), {"d": doc.id}).scalar()
    assert n_items == again > 0


def test_reaper_task_requeues_stuck_document(queue_mode, db, hospital, client, storage):
    pid = client.post("/patients", json={"full_name": "Stuck"}).json()["id"]
    files = {"file": ("rx.png", io.BytesIO(b"img"), "image/png")}
    doc_id = client.post("/documents", data={"patient_id": pid}, files=files).json()["id"]
    # Simulate a lost job: no queue row, document left in processing long ago.
    db.execute(text("TRUNCATE procrastinate_jobs CASCADE"))
    db.execute(
        text("UPDATE documents SET status='processing', updated_at = now() - interval '2 hours' WHERE id=:d"),
        {"d": uuid.UUID(doc_id)},
    )
    db.commit()

    async def defer_reaper():
        async with queue_app.open_async():
            await tasks.reap_stuck_jobs_task.defer_async(timestamp=0)

    asyncio.run(defer_reaper())
    run_worker(rounds=4)
    db.expire_all()
    assert db.get(Document, uuid.UUID(doc_id)).status == DocumentStatus.extracted
    reapers = jobs(db, task_name=tasks.REAPER_TASK)
    assert reapers and all(r["status"] == "succeeded" for r in reapers)


def test_visit_registration_pregenerates_summaries(queue_mode, db, hospital, client):
    fac, dept, rec = hospital
    pids = [client.post("/patients", json={"full_name": f"Next {i}"}).json()["id"] for i in range(4)]
    for pid in pids:
        assert client.post("/visits", json={"patient_id": pid, "department_id": str(dept.id)}).status_code == 201
    pregen = jobs(db, task_name=tasks.PREGEN_TASK)
    assert len(pregen) == 1  # collapsed by the queueing lock
    run_worker(queues=("llm",), rounds=4)
    db.expire_all()
    have = set(db.execute(select(Summary.patient_id)).scalars())
    # Default SUMMARY_PREGEN_AHEAD=3: the first three waiting patients.
    assert have == {uuid.UUID(p) for p in pids[:3]}
    assert db.execute(select(func.count()).select_from(Summary)).scalar_one() == 3
