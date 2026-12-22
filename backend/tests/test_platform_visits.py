"""OPD visits: tokens, the visit state machine, encounters, queue views,
worklist, CSV import, and the triage queue scoped to today's visits."""

from __future__ import annotations

import io
import uuid
from datetime import UTC, datetime

import pytest

from app.db.models import Encounter, Patient, Visit
from app.opd.visits import ALLOWED_TRANSITIONS, facility_today
from tests.platform_harness import (  # noqa: F401 - fixtures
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


@pytest.fixture()
def opd(db, client, actor):
    fac = make_facility(db)
    med = make_department(db, fac, "MED", "General Medicine")
    ortho = make_department(db, fac, "ORT", "Orthopaedics")
    rec = make_user(db, "reception")
    doc = make_user(db, "doctor")
    assign(db, rec, fac, "reception")
    assign(db, doc, fac, "doctor")
    assign(db, doc, fac, "doctor", med)
    actor.user = rec
    patients = [
        client.post("/patients", json={"full_name": n, "age": 40 + i, "abha_id": f"91-0000-0000-000{i}"}).json()
        for i, n in enumerate(["Asha", "Babu", "Chitra", "Dev"])
    ]
    return {"fac": fac, "med": med, "ortho": ortho, "rec": rec, "doc": doc, "patients": patients}


def _register(client, patient, dept, **extra):
    return client.post("/visits", json={"patient_id": patient["id"], "department_id": str(dept.id), **extra})


# ---------------------------------------------------------------------------
# Tokens
# ---------------------------------------------------------------------------
def test_tokens_are_sequential_per_department_and_day(client, opd):
    p = opd["patients"]
    r1 = _register(client, p[0], opd["med"], complaint="fever")
    r2 = _register(client, p[1], opd["med"])
    r3 = _register(client, p[0], opd["ortho"])
    assert r1.status_code == 201, r1.text
    assert (r1.json()["token_number"], r1.json()["token_label"]) == (1, "MED-001")
    assert (r2.json()["token_number"], r2.json()["token_label"]) == (2, "MED-002")
    # Another department has its own sequence.
    assert r3.json()["token_label"] == "ORT-001"
    assert r1.json()["status"] == "waiting" and r1.json()["checked_in_at"]


def test_one_active_visit_per_patient_department_day(client, opd):
    p = opd["patients"][0]
    assert _register(client, p, opd["med"]).status_code == 201
    r = _register(client, p, opd["med"])
    assert r.status_code == 409 and r.json()["detail"]["code"] == "visit_already_active"


def test_cancelled_visit_allows_new_token(client, opd):
    p = opd["patients"][0]
    v = _register(client, p, opd["med"]).json()
    client.post(f"/visits/{v['id']}/status", json={"status": "cancelled", "reason": "duplicate"})
    r = _register(client, p, opd["med"])
    assert r.status_code == 201 and r.json()["token_number"] == 2


def test_doctor_cannot_register_visits(client, opd, actor):
    actor.user = opd["doc"]
    assert _register(client, opd["patients"][0], opd["med"]).status_code == 403


def test_cannot_register_patient_of_other_facility(client, db, opd, actor):
    other = make_facility(db, "OTH", "Other")
    rec2 = make_user(db, "reception")
    assign(db, rec2, other, "reception")
    actor.user = rec2
    stranger = client.post("/patients", json={"full_name": "Stranger"}).json()
    actor.user = opd["rec"]
    r = _register(client, stranger, opd["med"])
    assert r.status_code == 404


# ---------------------------------------------------------------------------
# State machine + encounters
# ---------------------------------------------------------------------------
def test_full_visit_lifecycle_opens_and_closes_encounter(client, db, opd, actor):
    v = _register(client, opd["patients"][0], opd["med"], complaint="chest pain").json()
    r = client.post(f"/visits/{v['id']}/status", json={"status": "called"})
    assert r.status_code == 200 and r.json()["called_at"]

    # Reception cannot start the consult.
    r = client.post(f"/visits/{v['id']}/status", json={"status": "in_consult"})
    assert r.status_code == 403 and r.json()["detail"]["code"] == "doctor_required"

    actor.user = opd["doc"]
    r = client.post(f"/visits/{v['id']}/status", json={"status": "in_consult"})
    body = r.json()
    assert r.status_code == 200
    assert body["consult_started_at"] and body["encounter_id"]
    assert body["assigned_doctor_id"] == str(opd["doc"].id)
    enc = db.get(Encounter, uuid.UUID(body["encounter_id"]))
    assert enc.status == "in_progress" and enc.reason == "chest pain"
    assert enc.department_id == opd["med"].id and enc.practitioner_user_id == opd["doc"].id

    r = client.post(f"/visits/{v['id']}/status", json={"status": "done"})
    assert r.status_code == 200 and r.json()["completed_at"]
    db.expire_all()
    enc = db.get(Encounter, uuid.UUID(body["encounter_id"]))
    assert enc.status == "finished" and enc.ended_at is not None

    # Terminal.
    r = client.post(f"/visits/{v['id']}/status", json={"status": "waiting"})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "invalid_transition"


@pytest.mark.parametrize(
    "path,ok",
    [
        (["called", "waiting", "called"], True),
        (["no_show", "waiting"], True),
        (["done"], False),
        (["cancelled", "waiting"], False),
        (["no_show", "called"], False),
    ],
)
def test_transition_rules(client, opd, actor, path, ok):
    actor.user = opd["doc"]
    v = None
    actor.user = opd["rec"]
    v = _register(client, opd["patients"][1], opd["med"]).json()
    actor.user = opd["doc"]
    codes = [client.post(f"/visits/{v['id']}/status", json={"status": s}).status_code for s in path]
    assert (codes[-1] == 200) is ok
    assert all(c == 200 for c in codes[:-1])


def test_transition_table_is_closed():
    statuses = set(ALLOWED_TRANSITIONS)
    for targets in ALLOWED_TRANSITIONS.values():
        assert targets <= statuses
    assert ALLOWED_TRANSITIONS["done"] == frozenset() == ALLOWED_TRANSITIONS["cancelled"]


# ---------------------------------------------------------------------------
# Queue views
# ---------------------------------------------------------------------------
def test_queue_token_order_is_stable_and_paginated(client, opd):
    for p in opd["patients"]:
        _register(client, p, opd["med"])
    page1 = client.get(f"/departments/{opd['med'].id}/queue?limit=3").json()
    page2 = client.get(f"/departments/{opd['med'].id}/queue?limit=3&offset=3").json()
    assert page1["total"] == 4
    labels = [i["token_label"] for i in page1["items"] + page2["items"]]
    assert labels == ["MED-001", "MED-002", "MED-003", "MED-004"]
    assert all(i["suggested_rank"] is None for i in page1["items"])
    waiting = client.get(f"/departments/{opd['med'].id}/queue?status=waiting").json()
    assert waiting["total"] == 4


def test_suggested_order_respects_staff_override_and_hides_score(client, opd):
    visits = [_register(client, p, opd["med"]).json() for p in opd["patients"]]
    # Staff push the last token to the front.
    r = client.post(f"/visits/{visits[3]['id']}/priority", json={"manual_priority": 0, "reason": "elderly"})
    assert r.status_code == 200
    q = client.get(f"/departments/{opd['med'].id}/queue?order=suggested").json()
    assert q["order"] == "suggested" and q["disclaimer"]
    first = q["items"][0]
    assert first["visit_id"] == visits[3]["id"] and first["suggested_rank"] == 1
    assert [i["suggested_rank"] for i in q["items"]] == [1, 2, 3, 4]
    for item in q["items"]:
        assert "score" not in item and "_score" not in item
    # The real queue is unchanged.
    q = client.get(f"/departments/{opd['med'].id}/queue").json()
    assert q["items"][0]["token_label"] == "MED-001"
    # Clearing the override.
    client.post(f"/visits/{visits[3]['id']}/priority", json={"manual_priority": None})
    q = client.get(f"/departments/{opd['med'].id}/queue?order=suggested").json()
    assert all(i["manual_priority"] is None for i in q["items"])


def test_display_board_shows_tokens_only(client, opd, actor):
    visits = [_register(client, p, opd["med"]).json() for p in opd["patients"][:3]]
    client.post(f"/visits/{visits[0]['id']}/status", json={"status": "called"})
    board = client.get(f"/departments/{opd['med'].id}/queue/display").json()
    assert board["now_serving"] == ["MED-001"]
    assert board["up_next"] == ["MED-002", "MED-003"]
    text = str(board)
    for p in opd["patients"]:
        assert p["full_name"] not in text


def test_doctor_worklist(client, db, opd, actor):
    p = opd["patients"]
    v_med = _register(client, p[0], opd["med"]).json()
    v_ortho = _register(client, p[1], opd["ortho"]).json()
    v_mine = _register(client, p[2], opd["ortho"], assigned_doctor_id=str(opd["doc"].id)).json()
    actor.user = opd["doc"]
    ids = [v["id"] for v in client.get("/visits/worklist").json()]
    # Unassigned visits in my department + anything assigned to me.
    assert v_med["id"] in ids and v_mine["id"] in ids
    assert v_ortho["id"] not in ids
    ids = [v["id"] for v in client.get("/visits/worklist?include_unassigned=false").json()]
    assert ids == [v_mine["id"]]
    actor.user = opd["rec"]
    assert client.get("/visits/worklist").status_code == 403


def test_worklist_carries_patient_display_fields_and_is_audited(client, db, opd, actor):
    from sqlalchemy import select

    from app.db.models import AuditLog

    p = opd["patients"]
    patient = db.get(Patient, uuid.UUID(p[0]["id"]))
    patient.sex = "F"
    db.commit()
    v = _register(client, p[0], opd["med"]).json()
    # Another facility's visit never appears, even assigned to me.
    other = make_facility(db, code="OTH")
    other_dept = make_department(db, other, "GEN", "General")
    stranger = Patient(full_name="Outside Person", facility_id=other.id, uhid="OTH-1")
    db.add(stranger)
    db.flush()
    db.add(
        Visit(
            patient_id=stranger.id, facility_id=other.id, department_id=other_dept.id,
            visit_date=facility_today(other),
            token_number=1, token_label="GEN-001", status="waiting", source="walk_in",
            assigned_doctor_id=opd["doc"].id, checked_in_at=datetime.now(UTC),
        )
    )
    db.commit()

    actor.user = opd["doc"]
    rows = client.get("/visits/worklist").json()
    assert [r["id"] for r in rows] == [v["id"]]
    row = rows[0]
    assert row["patient_name"] == "Asha"
    assert row["uhid"] == patient.uhid and row["uhid"]
    assert row["age"] == 40
    assert row["sex"] == "F"
    assert "Outside Person" not in str(rows)

    # audit_logs is append-only and not truncated between Postgres tests,
    # so look only at this doctor's rows.
    audit = db.execute(
        select(AuditLog).where(
            AuditLog.resource_type == "worklist", AuditLog.actor_user_id == opd["doc"].id
        )
    ).scalars().all()
    assert len(audit) == 1 and audit[0].outcome == 200


def test_csv_import(client, db, opd):
    p = opd["patients"]
    uhid0 = db.get(Patient, uuid.UUID(p[0]["id"])).uhid
    csv_text = (
        "uhid,abha_id,complaint,external_ref\n"
        f"{uhid0},,cough,SS-1\n"
        f",{p[1]['abha_id']},,SS-2\n"
        "NO-SUCH,,,\n"
        f"{uhid0},,again,\n"
    )
    files = {"file": ("tokens.csv", io.BytesIO(csv_text.encode()), "text/csv")}
    r = client.post(f"/departments/{opd['med'].id}/visits/import?dry_run=true", files=files)
    assert r.status_code == 200, r.text
    assert r.json()["dry_run"] is True and r.json()["created"] == 2
    assert db.query(Visit).count() == 0

    files = {"file": ("tokens.csv", io.BytesIO(csv_text.encode()), "text/csv")}
    body = client.post(f"/departments/{opd['med'].id}/visits/import", files=files).json()
    assert body["created"] == 2 and body["tokens"] == ["MED-001", "MED-002"]
    codes = {e["row"]: e["code"] for e in body["errors"]}
    assert codes == {4: "patient_not_found", 5: "visit_already_active"}
    v = db.query(Visit).filter(Visit.token_number == 1).one()
    assert v.source == "import" and v.external_ref == "SS-1"


def test_csv_import_requires_identifier_column(client, opd):
    files = {"file": ("t.csv", io.BytesIO(b"name,complaint\nA,b\n"), "text/csv")}
    r = client.post(f"/departments/{opd['med'].id}/visits/import", files=files)
    assert r.status_code == 422 and r.json()["detail"]["code"] == "missing_columns"


# ---------------------------------------------------------------------------
# Triage queue: today's visits only, never every patient ever
# ---------------------------------------------------------------------------
def test_triage_queue_is_scoped_to_todays_visits(client, opd):
    p = opd["patients"]
    _register(client, p[0], opd["med"], complaint="chest pain and breathlessness")
    _register(client, p[1], opd["ortho"])
    q = client.get(f"/triage/queue?department_id={opd['med'].id}").json()
    assert [e["patient_name"] for e in q["arrival_ordered"]] == ["Asha"]
    assert q["arrival_ordered"][0]["token_label"] == "MED-001"
    # Across my facility: both visits, but not the two patients with no visit.
    q = client.get("/triage/queue").json()
    assert sorted(e["patient_name"] for e in q["arrival_ordered"]) == ["Asha", "Babu"]


def test_queue_of_other_facility_department_is_hidden(client, db, opd, actor):
    other = make_facility(db, "OTH", "Other")
    dept = make_department(db, other, "MED")
    assert client.get(f"/departments/{dept.id}/queue").status_code == 404
    assert client.get(f"/triage/queue?department_id={dept.id}").status_code == 404
