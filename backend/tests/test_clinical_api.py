"""Wave 2 API: document file streaming, observations, patient search,
summary feedback, waiting-room display tokens, the shared translation cache
and the auth user payload."""

from __future__ import annotations

import io
import uuid
from datetime import date, datetime, timedelta, timezone

import pytest
from botocore.response import StreamingBody
from sqlalchemy import func, select

from app.api import documents as documents_api
from app.core.storage import ObjectNotFound, ObjectStream
from app.db.feedback_display_models import DisplayToken, SummaryFeedback, SummaryViewCache
from app.db.models import (
    AuditAction,
    AuditLog,
    ClinicalItem,
    ClinicalItemKind,
    Department,
    Document,
    DocumentStatus,
    DocumentType,
    Facility,
    Patient,
    Summary,
    Visit,
)
from app.opd.visits import facility_today
from tests.conftest import bearer_for, default_facility, login

PATIENT_NAME = "Kamala Devi Reddy"
NOTE_TEXT = "Kamala's HbA1c from March is missing"


def _rows(db, since: int, action: AuditAction) -> list[AuditLog]:
    return list(
        db.execute(
            select(AuditLog)
            .where(AuditLog.seq > since, AuditLog.action == action)
            .order_by(AuditLog.seq)
        ).scalars()
    )


@pytest.fixture()
def users(make_user):
    return {
        "reception": make_user("reception"),
        "doctor": make_user("doctor"),
        "admin": make_user("admin", mfa_enabled=True),
    }


@pytest.fixture()
def patient(db) -> Patient:
    p = Patient(
        full_name=PATIENT_NAME, phone="9876500001", abha_id="91-1111-2222-3333", uhid="TEST-000101"
    )
    db.add(p)
    db.commit()
    db.refresh(p)
    return p


@pytest.fixture()
def other_patient(db) -> Patient:
    """A patient at another hospital, outside every test user's scope."""
    other = Facility(id=uuid.uuid4(), name="Other Hospital", code=f"O{uuid.uuid4().hex[:6]}")
    db.add(other)
    db.flush()
    p = Patient(full_name="Outside Patient", phone="9876500099", facility_id=other.id)
    db.add(p)
    db.commit()
    db.refresh(p)
    return p


def _document(db, patient, *, filename="report.pdf", content_type="application/pdf", key="k/1.pdf"):
    doc = Document(
        patient_id=patient.id,
        doc_type=DocumentType.other,
        status=DocumentStatus.extracted,
        filename=filename,
        content_type=content_type,
        storage_key=key,
        size_bytes=0,
    )
    db.add(doc)
    db.commit()
    db.refresh(doc)
    return doc


# ---------------------------------------------------------------------------
# GET /documents/{id}/file
# ---------------------------------------------------------------------------
class _TrackingBody(StreamingBody):
    """A real botocore StreamingBody that records reads and close()."""

    def __init__(self, data: bytes):
        super().__init__(io.BytesIO(data), len(data))
        self.reads = 0
        self.was_closed = False

    def read(self, amt=None):
        self.reads += 1
        return super().read(amt)

    def close(self):
        self.was_closed = True
        super().close()


@pytest.fixture()
def fake_store(monkeypatch):
    store: dict[str, bytes] = {}
    bodies: list[_TrackingBody] = []

    def _open(key):
        if key == "boom":
            raise RuntimeError("storage down")
        if key not in store:
            raise ObjectNotFound(key)
        body = _TrackingBody(store[key])
        bodies.append(body)
        return ObjectStream(body=body, content_length=len(store[key]))

    monkeypatch.setattr(documents_api, "open_object", _open)
    return store, bodies


def test_file_streams_bytes_with_safe_headers(client, db, users, patient, fake_store, audit_start):
    store, bodies = fake_store
    data = b"%PDF-1.7\n" + bytes(range(256)) * 1200  # ~300 KB: several chunks
    store["k/1.pdf"] = data
    doc = _document(db, patient)

    for role in ("doctor", "reception"):
        resp = client.get(f"/documents/{doc.id}/file", headers=bearer_for(users[role]))
        assert resp.status_code == 200, resp.text
        assert resp.content == data
        assert resp.headers["content-type"] == "application/pdf"
        assert resp.headers["content-length"] == str(len(data))
        assert resp.headers["content-disposition"].startswith('inline; filename="report.pdf"')
        assert resp.headers["cache-control"] == "no-store"
        assert resp.headers["x-content-type-options"] == "nosniff"
    # Read in bounded chunks, never in one go, and the S3 body was released.
    assert all(b.reads > 2 and b.was_closed for b in bodies)

    rows = _rows(db, audit_start, AuditAction.view_document)
    file_rows = [r for r in rows if r.resource_type == "document_file" and r.outcome == 200]
    assert len(file_rows) == 2
    assert file_rows[0].patient_id == patient.id and file_rows[0].resource_id == doc.id


def test_file_header_cannot_be_split_and_unknown_types_download(client, db, users, patient, fake_store):
    store, _ = fake_store
    store["k/2"] = b"DICM-ish"
    doc = _document(
        db, patient, filename='scan"\r\nX-Evil: 1.dcm', content_type="application/dicom", key="k/2"
    )
    resp = client.get(f"/documents/{doc.id}/file", headers=bearer_for(users["doctor"]))
    assert resp.status_code == 200
    assert "x-evil" not in {k.lower() for k in resp.headers}
    disposition = resp.headers["content-disposition"]
    assert disposition.startswith("attachment; ")
    assert '"' not in disposition.split('filename="', 1)[1].split('"', 1)[0]
    assert resp.headers["content-type"] == "application/octet-stream"


def test_file_errors(client, db, users, patient, other_patient, fake_store):
    doctor = bearer_for(users["doctor"])
    missing = _document(db, patient, key="nope")
    assert client.get(f"/documents/{missing.id}/file", headers=doctor).json()["detail"]["code"] == (
        "document_file_missing"
    )
    broken = _document(db, patient, key="boom")
    resp = client.get(f"/documents/{broken.id}/file", headers=doctor)
    assert resp.status_code == 502 and resp.json()["detail"]["code"] == "storage_unavailable"
    assert client.get(f"/documents/{uuid.uuid4()}/file", headers=doctor).status_code == 404
    foreign = _document(db, other_patient, key="k/1.pdf")
    fake_store[0]["k/1.pdf"] = b"%PDF-1.7 secret"
    resp = client.get(f"/documents/{foreign.id}/file", headers=doctor)
    assert resp.status_code == 404
    assert b"secret" not in resp.content
    assert client.get(f"/documents/{missing.id}/file", headers=bearer_for(users["admin"])).status_code == 403


# ---------------------------------------------------------------------------
# GET /patients/{id}/observations
# ---------------------------------------------------------------------------
def _item(db, patient, doc, label, *, kind=ClinicalItemKind.observation, **fields):
    item = ClinicalItem(
        patient_id=patient.id, source_document_id=doc.id, kind=kind, label=label, **fields
    )
    db.add(item)
    return item


def test_observations_shape_order_and_filtering(client, db, users, patient, audit_start):
    doc = _document(db, patient)
    _item(
        db, patient, doc, "HbA1c", value="8.2", unit="%", effective_date=date(2026, 6, 1),
        verified=True, review_status="verified", confidence=0.93,
        data={
            "value_num": 8.2,
            "reference_range": {"low": 4.0, "high": 5.6, "text": "4.0-5.6", "source": "report"},
            "flag": "H",
            "citation": {"page": 1, "bbox": [0.1, 0.2, 0.5, 0.25], "quote": "HbA1c 8.2 %"},
            "ocr": {"engines": ["a"], "agreement": "single", "alternatives": []},
        },
    )
    _item(db, patient, doc, "hba1c", value="7.1", effective_date=date(2026, 1, 5), review_status="pending")
    _item(db, patient, doc, "HbA1c", value="7.9", effective_date=None, review_status="edited", verified=True)
    _item(db, patient, doc, "Creatinine", value="1.1", data={"value_num": "1.1", "flag": "high",
          "reference_range": "0.6-1.2", "citation": {"bbox": [1, 2]}})
    _item(db, patient, doc, "HbA1c", value="99", review_status="rejected")
    _item(db, patient, doc, "Metformin", kind=ClinicalItemKind.medication)
    db.commit()

    resp = client.get(f"/patients/{patient.id}/observations", headers=bearer_for(users["reception"]))
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert [(o["label"], o["value"]) for o in body] == [
        ("Creatinine", "1.1"),
        ("hba1c", "7.1"),
        ("HbA1c", "8.2"),
        ("HbA1c", "7.9"),  # undated sorts last
    ]
    creat, older, latest, undated = body
    assert set(latest) == {
        "id", "label", "value", "value_num", "unit", "effective_date", "reference_range", "flag",
        "verified", "review_status", "confidence", "source_document_id", "citation",
    }
    assert latest["value_num"] == 8.2 and latest["flag"] == "H"
    assert latest["reference_range"] == {"low": 4.0, "high": 5.6, "text": "4.0-5.6", "source": "report"}
    assert latest["citation"] == {"page": 1, "bbox": [0.1, 0.2, 0.5, 0.25], "quote": "HbA1c 8.2 %"}
    assert latest["source_document_id"] == str(doc.id)
    assert older["verified"] is False and older["review_status"] == "pending"
    # Malformed data keys are dropped, never raised or passed through.
    assert creat["value_num"] is None and creat["flag"] is None
    assert creat["reference_range"] is None and creat["citation"] is None

    only = client.get(
        f"/patients/{patient.id}/observations?label=HBA1C&limit=2", headers=bearer_for(users["doctor"])
    ).json()
    assert [o["value"] for o in only] == ["7.1", "8.2"]

    rows = [r for r in _rows(db, audit_start, AuditAction.view_clinical_data) if r.outcome == 200]
    assert len(rows) == 2 and rows[0].patient_id == patient.id
    assert rows[0].resource_type == "observations"


def test_observations_scope_and_roles(client, users, other_patient):
    url = f"/patients/{other_patient.id}/observations"
    assert client.get(url, headers=bearer_for(users["doctor"])).status_code == 404
    assert client.get(url, headers=bearer_for(users["admin"])).status_code == 403
    assert client.get(f"/patients/{uuid.uuid4()}/observations", headers=bearer_for(users["doctor"])).status_code == 404


# ---------------------------------------------------------------------------
# GET /patients?q=
# ---------------------------------------------------------------------------
def test_patient_search_and_total_count(client, db, users, patient, other_patient):
    for i in range(4):
        db.add(Patient(full_name=f"Kamala Test {i}", phone=f"90000000{i}{i}"))
    db.add(Patient(full_name="100% Pure Name"))
    db.commit()
    h = bearer_for(users["reception"])

    resp = client.get("/patients?q=kamala&limit=2", headers=h)
    assert resp.status_code == 200
    assert len(resp.json()) == 2
    assert resp.headers["x-total-count"] == "5"

    for exact in (patient.uhid, patient.phone, patient.abha_id):
        resp = client.get("/patients", params={"q": exact}, headers=h)
        assert [p["id"] for p in resp.json()] == [str(patient.id)], exact
        assert resp.headers["x-total-count"] == "1"
    # Partial identifiers do not match, LIKE wildcards are literal.
    assert client.get("/patients?q=98765", headers=h).headers["x-total-count"] == "0"
    assert client.get("/patients", params={"q": "%"}, headers=h).headers["x-total-count"] == "1"
    # Facility scoped: the other hospital's patient is never found.
    assert client.get("/patients?q=Outside", headers=h).headers["x-total-count"] == "0"
    total = client.get("/patients", headers=h).headers["x-total-count"]
    assert total == "6"


def test_total_count_is_exposed_to_cors_clients(client, users):
    resp = client.get(
        "/patients", headers={**bearer_for(users["doctor"]), "Origin": "http://localhost:3000"}
    )
    exposed = resp.headers.get("access-control-expose-headers", "")
    assert "X-Total-Count" in [h.strip() for h in exposed.split(",")]


# ---------------------------------------------------------------------------
# Summary feedback
# ---------------------------------------------------------------------------
SECTIONS = [
    {"key": "medications", "title": "Medications", "items": [{"text": "Metformin 500 mg", "citations": []}]},
    {"key": "flags", "title": "Flags", "items": []},
]


@pytest.fixture()
def summary(db, patient) -> Summary:
    s = Summary(patient_id=patient.id, language="en", sections=SECTIONS, generation_metadata={})
    db.add(s)
    db.commit()
    db.refresh(s)
    return s


def test_feedback_create_and_audit(client, db, users, summary, audit_start):
    resp = client.post(
        f"/summaries/{summary.id}/feedback",
        json={"section_key": "medications", "item_index": 0, "kind": "wrong", "note": NOTE_TEXT},
        headers=bearer_for(users["doctor"]),
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert set(body) == {"id", "created_at"}
    row = db.get(SummaryFeedback, uuid.UUID(body["id"]))
    assert row.author_user_id == users["doctor"].id and row.facility_id == default_facility(db).id
    audits = _rows(db, audit_start, AuditAction.summary_feedback)
    assert len(audits) == 1
    assert audits[0].resource_id == summary.id and audits[0].patient_id == summary.patient_id
    assert audits[0].outcome == 201


@pytest.mark.parametrize(
    "payload,code",
    [
        ({"section_key": "nope", "kind": "missing"}, "unknown_section"),
        ({"section_key": "medications", "item_index": 3, "kind": "wrong"}, "unknown_item"),
        ({"section_key": "flags", "kind": "awful"}, None),
        ({"section_key": "flags", "kind": "unclear", "note": "x" * 501}, None),
        ({"section_key": "Flags!", "kind": "unclear"}, None),
    ],
)
def test_feedback_validation(client, users, summary, payload, code):
    resp = client.post(
        f"/summaries/{summary.id}/feedback", json=payload, headers=bearer_for(users["doctor"])
    )
    assert resp.status_code == 422
    if code:
        assert resp.json()["detail"]["code"] == code


def test_feedback_roles_and_scope(client, db, users, summary, other_patient):
    body = {"section_key": "flags", "kind": "helpful"}
    url = f"/summaries/{summary.id}/feedback"
    assert client.post(url, json=body, headers=bearer_for(users["reception"])).status_code == 403
    assert client.post(url, json=body, headers=bearer_for(users["admin"])).status_code == 403
    foreign = Summary(patient_id=other_patient.id, language="en", sections=SECTIONS)
    db.add(foreign)
    db.commit()
    resp = client.post(f"/summaries/{foreign.id}/feedback", json=body, headers=bearer_for(users["doctor"]))
    assert resp.status_code == 404
    assert client.post(
        f"/summaries/{uuid.uuid4()}/feedback", json=body, headers=bearer_for(users["doctor"])
    ).status_code == 404


def test_admin_feedback_aggregates_without_identity(client, db, users, summary, audit_start):
    doctor = bearer_for(users["doctor"])
    for payload in (
        {"section_key": "medications", "item_index": 0, "kind": "wrong", "note": NOTE_TEXT},
        {"section_key": "medications", "kind": "missing"},
        {"section_key": "flags", "kind": "helpful"},
        {"section_key": "flags", "kind": "helpful"},
    ):
        assert client.post(f"/summaries/{summary.id}/feedback", json=payload, headers=doctor).status_code == 201

    resp = client.get("/admin/feedback", headers=bearer_for(users["admin"]))
    assert resp.status_code == 200, resp.text
    report = resp.json()
    assert report["total"] == 4
    assert report["by_kind"] == {"wrong": 1, "missing": 1, "unclear": 0, "helpful": 2}
    by_section = {s["section_key"]: s for s in report["by_section"]}
    assert by_section["medications"]["total"] == 2 and by_section["flags"]["by_kind"]["helpful"] == 2
    assert len(report["latest"]) == 4
    assert sum(e["has_note"] for e in report["latest"]) == 1
    # No patient identity and no free text reach the admin.
    assert PATIENT_NAME not in resp.text and "Kamala" not in resp.text
    assert str(summary.patient_id) not in resp.text
    assert all("note" not in e and "patient_id" not in e for e in report["latest"])

    future = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
    assert client.get("/admin/feedback", params={"since": future}, headers=bearer_for(users["admin"])).json()["total"] == 0
    assert client.get("/admin/feedback", headers=doctor).status_code == 403
    assert _rows(db, audit_start, AuditAction.view_feedback)


# ---------------------------------------------------------------------------
# Waiting-room display tokens
# ---------------------------------------------------------------------------
@pytest.fixture()
def department(db, patient) -> Department:
    facility = default_facility(db)
    dept = Department(facility_id=facility.id, name="General Medicine", code="MED", token_prefix="MED")
    db.add(dept)
    db.flush()
    today = facility_today(facility)
    now = datetime.now(timezone.utc)
    statuses = ["in_consult", "called", "waiting", "waiting", "done"]
    for n, st in enumerate(statuses, start=1):
        p = patient if n == 1 else Patient(full_name=f"{PATIENT_NAME} {n}", facility_id=facility.id)
        if n != 1:
            db.add(p)
            db.flush()
        db.add(
            Visit(
                patient_id=p.id, facility_id=facility.id, department_id=dept.id,
                visit_date=today, token_number=n, token_label=f"MED-{n:03d}", status=st,
                checked_in_at=now, complaint="chest pain and fever",
            )
        )
    db.commit()
    return dept


def _issue(client, users, department, **body):
    return client.post(
        f"/departments/{department.id}/display-tokens", json=body or None, headers=bearer_for(users["admin"])
    )


def test_display_token_lifecycle(client, db, users, department, audit_start):
    resp = _issue(client, users, department, label="Waiting hall TV")
    assert resp.status_code == 201, resp.text
    issued = resp.json()
    token = issued["token"]
    assert len(token) >= 43 and issued["url_path"] == f"/display/{token}"
    row = db.get(DisplayToken, uuid.UUID(issued["id"]))
    assert row.token_hash != token and token not in row.token_hash  # stored hashed

    board = client.get(issued["url_path"])  # no credentials at all
    assert board.status_code == 200, board.text
    data = board.json()
    assert set(data) == {"department", "now_serving", "next", "updated_at"}
    assert data["department"] == {"name": "General Medicine"}
    assert data["now_serving"] == ["MED-001", "MED-002"]
    assert data["next"] == ["MED-003", "MED-004"]
    assert "Kamala" not in board.text and "chest" not in board.text
    assert board.headers["cache-control"] == "no-store"

    listed = client.get(f"/departments/{department.id}/display-tokens", headers=bearer_for(users["admin"]))
    assert listed.status_code == 200 and token not in listed.text
    assert listed.json()[0]["active"] is True

    revoke = client.delete(f"/display-tokens/{issued['id']}", headers=bearer_for(users["admin"]))
    assert revoke.status_code == 204
    gone = client.get(issued["url_path"])
    assert gone.status_code == 404 and gone.json()["detail"]["code"] == "display_token_invalid"
    assert client.delete(f"/display-tokens/{issued['id']}", headers=bearer_for(users["admin"])).status_code == 204

    assert _rows(db, audit_start, AuditAction.display_token_create)
    assert len([r for r in _rows(db, audit_start, AuditAction.display_token_revoke) if r.outcome == 204]) == 2


def test_display_token_expired_unknown_and_roles(client, db, users, department):
    issued = _issue(client, users, department).json()
    row = db.get(DisplayToken, uuid.UUID(issued["id"]))
    row.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
    db.commit()
    assert client.get(issued["url_path"]).status_code == 404
    assert client.get("/display/not-a-real-token").status_code == 404
    assert client.get("/display/" + "a" * 300).status_code == 404
    for role in ("doctor", "reception"):
        resp = client.post(
            f"/departments/{department.id}/display-tokens", json={}, headers=bearer_for(users[role])
        )
        assert resp.status_code == 403
    assert client.post(f"/departments/{department.id}/display-tokens", json={}).status_code == 401
    assert _issue(client, users, type("D", (), {"id": uuid.uuid4()})).status_code == 404


def test_display_is_rate_limited(client, users, department, security_settings, monkeypatch):
    monkeypatch.setattr(security_settings, "rate_limit_display", "3/minute")
    path = _issue(client, users, department).json()["url_path"]
    codes = [client.get(path).status_code for _ in range(4)]
    assert codes[:3] == [200, 200, 200]
    assert codes[3] == 429
    limited = client.get(path)
    assert limited.status_code == 429 and int(limited.headers["retry-after"]) >= 1


# ---------------------------------------------------------------------------
# Shared translation / plain-language cache
# ---------------------------------------------------------------------------
def test_translation_cache_is_shared_in_the_database(client, db, users, summary, monkeypatch):
    from app.api import language as language_api

    calls = {"translate": 0, "plain": 0}
    real_translate, real_plain = language_api.translate_sections, language_api.plain_language

    def counting_translate(sections, lang):
        calls["translate"] += 1
        return real_translate(sections, lang)

    def counting_plain(sections, lang):
        calls["plain"] += 1
        return real_plain(sections, lang)

    monkeypatch.setattr(language_api, "translate_sections", counting_translate)
    monkeypatch.setattr(language_api, "plain_language", counting_plain)
    h = bearer_for(users["doctor"])
    summaries_before = db.execute(select(func.count()).select_from(Summary)).scalar_one()

    first = client.get(f"/patients/{summary.patient_id}/summary/translated?lang=hi", headers=h)
    second = client.get(f"/patients/{summary.patient_id}/summary/translated?lang=hi", headers=h)
    assert first.status_code == second.status_code == 200
    assert first.json()["sections"] == second.json()["sections"]
    plain1 = client.get(f"/patients/{summary.patient_id}/summary/plain?lang=te", headers=h).json()
    plain2 = client.get(f"/patients/{summary.patient_id}/summary/plain?lang=te", headers=h).json()
    assert plain1["text"] == plain2["text"]
    assert calls == {"translate": 1, "plain": 1}

    db.expire_all()
    keys = {
        (r.language, r.mode)
        for r in db.execute(
            select(SummaryViewCache).where(SummaryViewCache.summary_id == summary.id)
        ).scalars()
    }
    assert keys == {("hi", "translated"), ("te", "plain")}
    # GET still never writes a summary.
    assert db.execute(select(func.count()).select_from(Summary)).scalar_one() == summaries_before


# ---------------------------------------------------------------------------
# Auth payload
# ---------------------------------------------------------------------------
def test_login_and_me_carry_setup_flags(client, make_user):
    user = make_user("doctor", must_change_password=True)
    resp = login(client, user.email)
    assert resp.status_code == 200, resp.text
    payload = resp.json()["user"]
    assert payload["must_change_password"] is True and payload["mfa_enabled"] is False
    me = client.get("/auth/me")
    assert me.status_code == 200
    assert me.json()["must_change_password"] is True and me.json()["mfa_enabled"] is False



def test_clinical_item_read_exposes_extraction_data():
    from types import SimpleNamespace
    from uuid import uuid4

    from app.db.models import ClinicalItemKind
    from app.schemas.document import ClinicalItemRead

    data = {"ocr": {"agreement": "disagree", "alternatives": ["1.8"]}, "formulary": {"high_alert": True}}
    item = SimpleNamespace(
        id=uuid4(), kind=ClinicalItemKind.medication, label="Insulin", value="10", unit="units",
        effective_date=None, confidence=0.9, verified=False, source_document_id=uuid4(), data=data,
    )
    assert ClinicalItemRead.from_orm_item(item).data == data
