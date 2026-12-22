"""Summary citations carry page/box/quote; empty-record wording; staleness."""

from __future__ import annotations

import io
import uuid

import pytest
from sqlalchemy import select

from app.db.models import ClinicalItem, Document, DocumentStatus
from app.rag.citations import attach_locations, clean_bbox, clean_page, clean_quote
from app.safety.alerts import build_alerts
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
        db.execute(
            select(ClinicalItem).where(ClinicalItem.source_document_id == uuid.UUID(document_id))
        ).scalars()
    )


def _lines(summary, flags=False):
    for section in summary["sections"]:
        if (section["key"] == "flags") == flags:
            yield from section["items"]


def _alert_texts(summary):
    return [a["text"] for a in summary["alerts"] if a["kind"] == "missing_data"]


# ---------------------------------------------------------------------------
# Citations
# ---------------------------------------------------------------------------
def test_location_validators():
    assert clean_page(2) == 2 and clean_page(0) is None and clean_page(True) is None
    assert clean_page("2") is None and clean_page(3.0) == 3
    assert clean_bbox([0.1, 0.2, 0.5, 0.3]) == [0.1, 0.2, 0.5, 0.3]
    assert clean_bbox([0.5, 0.2, 0.1, 0.3]) is None  # x1 < x0
    assert clean_bbox([0, 0, 1.5, 1]) is None
    assert clean_bbox([0.1, 0.2, 0.3]) is None
    assert clean_bbox(["a", 0, 1, 1]) is None
    assert clean_quote("  HbA1c   8.2 % ") == "HbA1c 8.2 %"
    assert len(clean_quote("x" * 500)) == 200
    assert clean_quote(12) is None


def test_attach_locations_prefers_the_items_own_citation():
    context = [
        {"kind": "observation", "label": "HbA1c", "value": "8.2", "document_id": "d1", "item_id": "i1"},
        {"kind": "observation", "label": "LDL", "value": "140", "document_id": "d1", "item_id": "i2"},
    ]
    locations = {
        "i1": {"page": 2, "bbox": [0.1, 0.2, 0.5, 0.25], "quote": "HbA1c 8.2 %"},
        "i2": {"page": 1, "bbox": None, "quote": "LDL 140 mg/dL"},
    }
    sections = [
        {"key": "labs", "items": [
            {"text": "HbA1c 8.2 % (Dec 2026)", "citations": [
                # The model's own location is ignored when an item supplies one.
                {"document_id": "d1", "label": "Lab report", "page": 9, "quote": "made up"},
            ]},
            {"text": "LDL 140 mg/dL", "citations": [{"document_id": "d1", "label": "Lab report"}]},
            {"text": "Lipids reviewed", "citations": [{"document_id": "d1", "label": "Lab report"}]},
        ]},
    ]
    out = attach_locations(sections, context, locations)
    hba1c, ldl, vague = (i["citations"][0] for i in out[0]["items"])
    assert (hba1c["page"], hba1c["bbox"], hba1c["quote"]) == (2, [0.1, 0.2, 0.5, 0.25], "HbA1c 8.2 %")
    assert (ldl["page"], ldl["quote"]) == (1, "LDL 140 mg/dL")
    # No fact named in the line: no location rather than a wrong one.
    assert (vague["page"], vague["bbox"], vague["quote"]) == (None, None, None)


def test_attach_locations_validates_model_locations_against_the_source():
    context = [{"kind": "narrative", "label": "Discharged on day 4, afebrile.", "document_id": "d9"}]
    sections = [{"key": "encounters", "items": [
        {"text": "Discharged on day 4", "citations": [
            {"document_id": "d9", "label": "Discharge", "page": 3, "bbox": [0.1, 0.1, 0.9, 0.2],
             "quote": "Discharged on day 4"},
        ]},
        {"text": "Fever settled", "citations": [
            {"document_id": "d9", "label": "Discharge", "page": -1, "bbox": [0.1, 0.1, 0.9, 0.2],
             "quote": "Patient was never febrile"},
        ]},
    ]}]
    good, bad = (i["citations"][0] for i in attach_locations(sections, context, {})[0]["items"])
    assert (good["page"], good["bbox"], good["quote"]) == (3, [0.1, 0.1, 0.9, 0.2], "Discharged on day 4")
    # Invalid page drops the box too; a quote absent from the source is dropped.
    assert (bad["page"], bad["bbox"], bad["quote"]) == (None, None, None)


def test_summary_citations_carry_page_box_and_quote(client, db, ctx, actor):
    pid = ctx["patient"]["id"]
    doc = _upload(client, ctx["patient"])
    items = _items(db, doc["id"])
    assert items
    for n, item in enumerate(items):
        item.data = {**(item.data or {}), "citation": {
            "page": 1, "bbox": [0.1, 0.1 + n * 0.05, 0.6, 0.14 + n * 0.05], "quote": f"{item.label} {item.value or ''}"[:200],
        }}
    db.commit()
    client.post(f"/documents/{doc['id']}/verify")
    actor.user = ctx["doc"]
    assert client.post(f"/patients/{pid}/summary").status_code == 202
    s = client.get(f"/patients/{pid}/summary").json()

    cited = [c for line in _lines(s) for c in line["citations"]]
    assert cited, "verified items produced cited lines"
    located = [c for c in cited if c["page"] == 1]
    assert located, cited
    for c in located:
        assert len(c["bbox"]) == 4 and c["quote"]
        assert any(c["quote"].startswith(i.label) for i in items)
    # The faithfulness check still ran over the located lines.
    assert s["grounding"]["method"]
    assert all(line["grounded"] is True for line in _lines(s))


# ---------------------------------------------------------------------------
# Empty-record wording
# ---------------------------------------------------------------------------
def test_build_alerts_explains_an_empty_record():
    def texts(state):
        return [a["text"] for a in build_alerts([], state) if a["kind"] == "missing_data"]

    assert texts({"documents": 0}) == ["No documents uploaded yet for this patient."]
    assert texts({"documents": 2, "unprocessed_documents": 2}) == ["2 documents are not processed yet."]
    assert texts({"documents": 1, "awaiting_verification": 1}) == [
        "1 extracted item awaits verification; left out of this summary until verified."
    ]
    both = texts({"documents": 3, "awaiting_verification": 4, "unprocessed_documents": 1, "failed_documents": 1})
    assert both[0].startswith("4 extracted items await verification")
    assert "1 document is not processed yet." in both
    assert any("could not be read" in t for t in both)
    assert all("ingested" not in t for t in both)
    assert texts(None) == ["No verified clinical records for this patient yet."]


def test_summary_before_any_document(client, ctx, actor):
    actor.user = ctx["doc"]
    pid = ctx["patient"]["id"]
    client.post(f"/patients/{pid}/summary")
    s = client.get(f"/patients/{pid}/summary").json()
    assert _alert_texts(s) == ["No documents uploaded yet for this patient."]


def test_summary_with_unverified_items_counts_them_and_goes_stale_on_verify(client, db, ctx, actor):
    pid = ctx["patient"]["id"]
    doc = _upload(client, ctx["patient"])
    pending = _items(db, doc["id"])
    actor.user = ctx["doc"]
    client.post(f"/patients/{pid}/summary")
    s = client.get(f"/patients/{pid}/summary").json()
    texts = _alert_texts(s)
    n = len(pending)
    expected = f"{n} extracted item{' awaits' if n == 1 else 's await'} verification"
    assert any(t.startswith(expected) for t in texts), texts
    assert not any("ingested" in t for t in texts)
    assert s["is_stale"] is False

    # Correcting one item counts as verifying it: the summary is stale at once.
    actor.user = ctx["rec"]
    r = client.patch(f"/clinical-items/{pending[0].id}", json={"value": "1 g", "reason": "misread dose"})
    assert r.status_code == 200, r.text
    actor.user = ctx["doc"]
    assert client.get(f"/patients/{pid}/summary").json()["is_stale"] is True


def test_summary_with_unprocessed_document(client, db, ctx, actor):
    pid = ctx["patient"]["id"]
    doc = _upload(client, ctx["patient"])
    # Simulate a document still waiting for the worker: no items yet.
    for item in _items(db, doc["id"]):
        db.delete(item)
    row = db.get(Document, uuid.UUID(doc["id"]))
    row.status = DocumentStatus.processing
    db.commit()
    actor.user = ctx["doc"]
    client.post(f"/patients/{pid}/summary")
    s = client.get(f"/patients/{pid}/summary").json()
    assert _alert_texts(s) == ["1 document is not processed yet."]
