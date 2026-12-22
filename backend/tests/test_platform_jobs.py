"""Job pipeline (eager mode) and summary correctness.

Covers: upload -> ingestion, idempotent re-ingestion, retry/dead-letter
semantics of the job body, the reaper, re-process, GET routes never writing
summaries, unverified/rejected item exclusion, verification provenance and
summary staleness.
"""

from __future__ import annotations

import io
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select, update

from app.db.models import Chunk, ClinicalItem, Document, DocumentStatus, Summary
from app.ingestion import pipeline
from app.workers import tasks
from tests.platform_harness import (  # noqa: F401 - fixtures
    SessionLocal,
    actor,
    assign,
    client,
    db,
    engine,
    make_facility,
    make_user,
    storage,
)


@pytest.fixture()
def ctx(db, client, actor):
    fac = make_facility(db)
    rec = make_user(db, "reception")
    doc = make_user(db, "doctor")
    assign(db, rec, fac, "reception")
    assign(db, doc, fac, "doctor")
    actor.user = rec
    patient = client.post("/patients", json={"full_name": "Meena Rao", "age": 58}).json()
    return {"fac": fac, "rec": rec, "doc": doc, "patient": patient}


def _upload(client, patient, name="rx_metformin.png", doc_type="prescription"):
    files = {"file": (name, io.BytesIO(b"\x89PNG\r\n\x1a\n" + b"\x00" * 64), "image/png")}
    r = client.post("/documents", data={"patient_id": patient["id"], "doc_type": doc_type}, files=files)
    assert r.status_code == 201, r.text
    return r.json()


def _items(db, document_id):
    db.expire_all()
    return list(
        db.execute(select(ClinicalItem).where(ClinicalItem.source_document_id == uuid.UUID(document_id))).scalars()
    )


def _count(db, model):
    db.expire_all()
    return db.execute(select(func.count()).select_from(model)).scalar_one()


# ---------------------------------------------------------------------------
# Ingestion
# ---------------------------------------------------------------------------
def test_upload_runs_ingestion_after_commit(client, db, ctx):
    doc = _upload(client, ctx["patient"])
    detail = client.get(f"/documents/{doc['id']}").json()
    assert detail["status"] == "extracted"
    assert detail["processing_attempts"] == 1 and detail["processed_at"]
    assert detail["items"], "stub extraction produced items"
    assert all(i["review_status"] == "pending" and not i["verified"] for i in detail["items"])
    assert _count(db, Chunk) > 0


def _fixed_extraction(*_a, **_k):
    # Two distinct items every time: the seeded stub can de-duplicate a
    # prescription down to one item, which this test cannot use.
    return {
        "extracted_text": "Metformin 500 mg BD. Amlodipine 5 mg OD.",
        "items": [
            {"kind": "medication", "label": "Metformin", "value": "500 mg BD", "unit": None,
             "date": "2026-01-10", "confidence": 0.95, "data": {"stub": True}},
            {"kind": "medication", "label": "Amlodipine", "value": "5 mg OD", "unit": None,
             "date": "2026-01-10", "confidence": 0.95, "data": {"stub": True}},
        ],
    }


def test_reingestion_is_idempotent_and_keeps_review_state(client, db, ctx, monkeypatch):
    monkeypatch.setattr(pipeline.llm, "extract_document", _fixed_extraction)
    doc = _upload(client, ctx["patient"])
    before = _items(db, doc["id"])
    chunks_before = _count(db, Chunk)
    # Verify one item, reject another.
    first, second = before[0], before[1]
    assert client.post(f"/documents/{doc['id']}/verify", json={"item_ids": [str(first.id)]}).status_code == 200
    assert client.post(f"/clinical-items/{second.id}/reject", json={"reason": "not this patient"}).status_code == 200

    # Run the job body twice more, then the re-process endpoint.
    tasks.run_ingest(uuid.UUID(doc["id"]))
    tasks.run_ingest(uuid.UUID(doc["id"]))
    r = client.post(f"/documents/{doc['id']}/reprocess?force=true")
    assert r.status_code == 202, r.text

    after = _items(db, doc["id"])
    assert len(after) == len(before)
    assert {i.id for i in after} == {i.id for i in before}
    by_id = {i.id: i for i in after}
    assert by_id[first.id].review_status == "verified" and by_id[first.id].verified
    assert by_id[second.id].review_status == "rejected"
    assert _count(db, Chunk) == chunks_before


def test_verify_records_provenance_and_requires_extracted(client, db, ctx):
    doc = _upload(client, ctx["patient"])
    r = client.post(f"/documents/{doc['id']}/verify")
    items = r.json()["items"]
    assert all(i["verified"] and i["review_status"] == "verified" for i in items)
    assert all(i["verified_by_user_id"] == str(ctx["rec"].id) and i["verified_at"] for i in items)

    db.execute(update(Document).where(Document.id == uuid.UUID(doc["id"])).values(status=DocumentStatus.failed))
    db.commit()
    r = client.post(f"/documents/{doc['id']}/verify")
    assert r.status_code == 409 and r.json()["detail"]["code"] == "document_not_ready"


def test_failed_extraction_is_dead_lettered_without_leaking_text(client, db, ctx, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("Patient Meena Rao HbA1c 9.1")

    monkeypatch.setattr(pipeline.llm, "extract_document", boom)
    doc = _upload(client, ctx["patient"])
    status = client.get(f"/documents/{doc['id']}/processing").json()
    assert status["status"] == "failed" and status["attempts"] == 1
    assert status["error"] == "RuntimeError: processing failed"
    failed = client.get("/jobs/documents").json()
    assert failed["total"] == 1 and failed["items"][0]["document_id"] == doc["id"]

    monkeypatch.undo()
    monkeypatch.setattr("app.api.documents.put_object", lambda *a, **k: None)
    monkeypatch.setattr("app.ingestion.pipeline.get_object", lambda key: b"bytes")
    r = client.post(f"/documents/{doc['id']}/reprocess")
    assert r.status_code == 202
    assert client.get(f"/documents/{doc['id']}/processing").json()["status"] == "extracted"
    assert client.get("/jobs/documents").json()["total"] == 0


def test_retry_semantics_of_the_job_body(client, db, ctx, monkeypatch):
    doc = _upload(client, ctx["patient"])
    doc_id = uuid.UUID(doc["id"])
    monkeypatch.setattr(pipeline.llm, "extract_document", lambda *a, **k: (_ for _ in ()).throw(TimeoutError()))
    # Not the last attempt: raises so the queue retries; document not failed.
    with pytest.raises(TimeoutError):
        tasks.run_ingest(doc_id, attempt=0, final=False)
    db.expire_all()
    d = db.get(Document, doc_id)
    assert d.status == DocumentStatus.processing and d.error_reason == "TimeoutError: processing failed"
    # Last attempt: dead-letters instead of raising.
    assert tasks.run_ingest(doc_id, attempt=3, final=True) == "failed"
    db.expire_all()
    assert db.get(Document, doc_id).processing_attempts == 4


def test_permanent_error_is_not_retried(client, db, ctx):
    doc = _upload(client, ctx["patient"])
    doc_id = uuid.UUID(doc["id"])
    db.execute(update(Document).where(Document.id == doc_id).values(storage_key=None, status=DocumentStatus.uploaded))
    db.commit()
    assert tasks.run_ingest(doc_id, attempt=0, final=False) == "failed"
    db.expire_all()
    assert "no stored file" in db.get(Document, doc_id).error_reason


def test_reaper_requeues_stuck_and_dead_letters_exhausted(client, db, ctx):
    stuck = _upload(client, ctx["patient"], "a.png")
    spent = _upload(client, ctx["patient"], "b.png")
    old = datetime.now(timezone.utc) - timedelta(hours=2)
    db.execute(update(Document).where(Document.id == uuid.UUID(stuck["id"])).values(status=DocumentStatus.processing, processing_attempts=1, updated_at=old))
    db.execute(update(Document).where(Document.id == uuid.UUID(spent["id"])).values(status=DocumentStatus.processing, processing_attempts=99, updated_at=old))
    db.commit()
    requeued, dead = tasks.reap_documents(set())
    assert (requeued, dead) == (1, 1)
    db.expire_all()
    assert db.get(Document, uuid.UUID(stuck["id"])).status == DocumentStatus.extracted
    assert db.get(Document, uuid.UUID(spent["id"])).status == DocumentStatus.failed


def test_reaper_skips_documents_with_a_live_job(client, db, ctx):
    doc = _upload(client, ctx["patient"])
    old = datetime.now(timezone.utc) - timedelta(hours=2)
    db.execute(update(Document).where(Document.id == uuid.UUID(doc["id"])).values(status=DocumentStatus.processing, updated_at=old))
    db.commit()
    assert tasks.reap_documents({f"document:{doc['id']}"}) == (0, 0)


def test_reprocess_refuses_running_or_verified_without_force(client, db, ctx, actor):
    doc = _upload(client, ctx["patient"])
    client.post(f"/documents/{doc['id']}/verify")
    r = client.post(f"/documents/{doc['id']}/reprocess")
    assert r.status_code == 409 and r.json()["detail"]["code"] == "already_verified"
    db.execute(update(Document).where(Document.id == uuid.UUID(doc["id"])).values(status=DocumentStatus.processing))
    db.commit()
    r = client.post(f"/documents/{doc['id']}/reprocess")
    assert r.status_code == 409 and r.json()["detail"]["code"] == "already_processing"
    # Re-processing is a front-desk/admin action.
    actor.user = ctx["doc"]
    assert client.post(f"/documents/{doc['id']}/reprocess?force=true").status_code == 403


# ---------------------------------------------------------------------------
# Summaries: GET never writes, verification gate, staleness
# ---------------------------------------------------------------------------
def _summary_texts(summary: dict, *, flags: bool) -> list[str]:
    return [
        item["text"]
        for s in summary["sections"]
        if (s["key"] == "flags") == flags
        for item in s["items"]
    ]


def test_get_routes_never_write_summaries(client, db, ctx, actor):
    actor.user = ctx["doc"]  # summaries are doctor-only (role matrix)
    pid = ctx["patient"]["id"]
    assert client.get(f"/patients/{pid}/summary").status_code == 404
    assert client.get(f"/patients/{pid}/summary/translated?lang=hi").status_code == 404
    assert client.get(f"/patients/{pid}/summary/plain").status_code == 404
    assert _count(db, Summary) == 0

    assert client.post(f"/patients/{pid}/summary").status_code == 202
    assert _count(db, Summary) == 1
    latest = client.get(f"/patients/{pid}/summary").json()
    for _ in range(3):
        client.get(f"/patients/{pid}/summary")
        t = client.get(f"/patients/{pid}/summary/translated?lang=hi")
        p = client.get(f"/patients/{pid}/summary/plain?lang=ta")
        assert t.status_code == 200 and p.status_code == 200
        assert t.json()["id"] == latest["id"]
        assert p.json()["summary_id"] == latest["id"]
    assert _count(db, Summary) == 1
    assert client.get(f"/patients/{pid}/summary").json()["id"] == latest["id"]


def test_unverified_items_are_excluded_from_summary(client, db, ctx, actor):
    pid = ctx["patient"]["id"]
    doc = _upload(client, ctx["patient"])
    actor.user = ctx["doc"]  # summaries are doctor-only (role matrix)
    pending = _items(db, doc["id"])
    client.post(f"/patients/{pid}/summary")
    s = client.get(f"/patients/{pid}/summary").json()
    body = " ".join(_summary_texts(s, flags=False))
    for item in pending:
        assert item.label not in body
    flags = _summary_texts(s, flags=True)
    assert any("await verification" in f for f in flags)
    for f in flags:
        for item in pending:
            if item.value:
                assert f"{item.label} {item.value}" not in f
    assert s["unverified_item_count"] == len(pending)
    assert s["covered_document_ids"] == []
    assert s["is_stale"] is False
    for section in s["sections"]:
        if section["key"] != "flags":
            assert all(i["verified"] is True for i in section["items"])

    # Verify everything: the old summary is now stale; the new one uses them.
    client.post(f"/documents/{doc['id']}/verify")
    assert client.get(f"/patients/{pid}/summary").json()["is_stale"] is True
    client.post(f"/patients/{pid}/summary")
    s2 = client.get(f"/patients/{pid}/summary").json()
    assert s2["unverified_item_count"] == 0 and s2["is_stale"] is False
    assert s2["covered_document_ids"] == [doc["id"]]
    assert any(item.label in " ".join(_summary_texts(s2, flags=False)) for item in pending)


def test_rejected_items_never_reach_summary_and_edits_keep_original(client, db, ctx, actor):
    pid = ctx["patient"]["id"]
    # The offline stub seeds its extraction from the (random) document id, so
    # a document can come back with a single item; this test needs two.
    for _ in range(20):
        doc = _upload(client, ctx["patient"])
        items = _items(db, doc["id"])
        if len(items) >= 2:
            break
        # Verify the discarded document so it adds no unverified items.
        client.post(f"/documents/{doc['id']}/verify")
    assert len(items) >= 2
    actor.user = ctx["doc"]  # summaries are doctor-only (role matrix)
    client.post(f"/documents/{doc['id']}/verify")
    rejected, edited = items[0], items[1]
    r = client.post(f"/clinical-items/{rejected.id}/reject", json={"reason": "belongs to another patient"})
    assert r.json()["review_status"] == "rejected" and r.json()["verified"] is False
    r = client.patch(f"/clinical-items/{edited.id}", json={"label": "Corrected label XYZ", "reason": "misread"})
    body = r.json()
    assert body["review_status"] == "edited" and body["verified"] is True
    assert body["original_values"]["label"] == edited.label
    assert body["review_reason"] == "misread" and body["verified_by_user_id"] == str(ctx["doc"].id)

    # Bulk verify does not resurrect a rejected item.
    client.post(f"/documents/{doc['id']}/verify")
    assert _items(db, doc["id"])[0].review_status in ("rejected", "verified", "edited")
    assert {i.id: i.review_status for i in _items(db, doc["id"])}[rejected.id] == "rejected"

    client.post(f"/patients/{pid}/summary")
    s = client.get(f"/patients/{pid}/summary").json()
    text = " ".join(_summary_texts(s, flags=False) + _summary_texts(s, flags=True))
    db.expire_all()
    others = [
        i.label
        for i in db.execute(
            select(ClinicalItem).where(ClinicalItem.patient_id == uuid.UUID(pid))
        ).scalars()
        if i.id != rejected.id
    ]
    if rejected.label not in others:
        assert rejected.label not in text
    assert s["unverified_item_count"] == 0

    # Reset puts it back to pending (and therefore out of the summary body).
    r = client.post(f"/clinical-items/{rejected.id}/reset")
    assert r.json()["review_status"] == "pending"


def test_editing_twice_keeps_the_machine_original(client, db, ctx):
    doc = _upload(client, ctx["patient"])
    item = _items(db, doc["id"])[0]
    client.patch(f"/clinical-items/{item.id}", json={"value": "1", "reason": "first fix"})
    r = client.patch(f"/clinical-items/{item.id}", json={"value": "2", "reason": "second fix"})
    assert r.json()["original_values"]["value"] == item.value
    # The edited row survives re-ingestion (matched by its original key).
    tasks.run_ingest(uuid.UUID(doc["id"]))
    rows = _items(db, doc["id"])
    assert len([i for i in rows if i.id == item.id]) == 1
    assert {i.id: i.value for i in rows}[item.id] == "2"
