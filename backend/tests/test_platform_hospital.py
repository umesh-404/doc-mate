"""Hospital model: facilities, departments, assignments, UHIDs, duplicate
check, and facility scoping of patient reads."""

from __future__ import annotations

import uuid
from datetime import date

from app.db.models import Document, DocumentStatus, DocumentType, Patient
from tests.platform_harness import (  # noqa: F401 - fixtures
    FakeAdmin,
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


def _setup(db):
    a = make_facility(db, "GGH", "Govt General Hospital")
    b = make_facility(db, "DHB", "District Hospital B")
    rec_a = make_user(db, "reception")
    rec_b = make_user(db, "reception")
    assign(db, rec_a, a, "reception")
    assign(db, rec_b, b, "reception")
    return a, b, rec_a, rec_b


# ---------------------------------------------------------------------------
# Facilities / departments / assignments (admin)
# ---------------------------------------------------------------------------
def test_admin_creates_facility_department_and_assignment(client, db, actor):
    admin = FakeAdmin(make_user(db, "doctor"))
    actor.user = admin
    r = client.post("/facilities", json={"name": "Govt General Hospital", "code": "ggh", "hfr_id": "IN2710000001"})
    assert r.status_code == 201, r.text
    fac = r.json()
    assert fac["code"] == "GGH" and fac["timezone"] == "Asia/Kolkata"

    assert client.post("/facilities", json={"name": "Other", "code": "GGH"}).status_code == 409

    r = client.post(f"/facilities/{fac['id']}/departments", json={"name": "General Medicine", "code": "med"})
    assert r.status_code == 201
    dept = r.json()
    assert dept["token_prefix"] == "MED"

    doc = make_user(db, "doctor")
    r = client.post(
        "/staff-assignments",
        json={"user_id": str(doc.id), "facility_id": fac["id"], "department_id": dept["id"], "role_context": "doctor"},
    )
    assert r.status_code == 201
    # Idempotent: the same assignment again returns the existing row.
    r2 = client.post(
        "/staff-assignments",
        json={"user_id": str(doc.id), "facility_id": fac["id"], "department_id": dept["id"], "role_context": "doctor"},
    )
    assert r2.json()["id"] == r.json()["id"]

    # The doctor now sees exactly that facility.
    actor.user = doc
    facilities = client.get("/facilities").json()
    assert [f["code"] for f in facilities] == ["GGH"]
    assert client.get(f"/facilities/{fac['id']}/departments").json()[0]["code"] == "MED"


def test_non_admin_cannot_create_facility(client, db, actor):
    actor.user = make_user(db, "reception")
    r = client.post("/facilities", json={"name": "X Hospital", "code": "XH"})
    assert r.status_code == 403


def test_invalid_timezone_rejected(client, db, actor):
    actor.user = FakeAdmin(make_user(db, "doctor"))
    r = client.post("/facilities", json={"name": "X Hospital", "code": "XH", "timezone": "Mars/Base"})
    assert r.status_code == 422
    assert r.json()["detail"]["code"] == "invalid_timezone"


def test_facility_detail_hidden_from_unassigned_user(client, db, actor):
    a, b, rec_a, _ = _setup(db)
    actor.user = rec_a
    assert client.get(f"/facilities/{a.id}").status_code == 200
    assert client.get(f"/facilities/{b.id}").status_code == 404


# ---------------------------------------------------------------------------
# Patients: facility + UHID
# ---------------------------------------------------------------------------
def test_patient_gets_facility_and_generated_uhid(client, db, actor):
    a, _, rec_a, _ = _setup(db)
    actor.user = rec_a
    r1 = client.post("/patients", json={"full_name": "Ramesh Kumar"})
    r2 = client.post("/patients", json={"full_name": "Sita Devi"})
    assert r1.status_code == 201, r1.text
    p1, p2 = r1.json(), r2.json()
    assert p1["facility_id"] == str(a.id)
    year = date.today().year
    assert p1["uhid"] == f"GGH-{year}-000001"
    assert p2["uhid"] == f"GGH-{year}-000002"


def test_supplied_uhid_is_unique_per_facility(client, db, actor):
    a, b, rec_a, rec_b = _setup(db)
    actor.user = rec_a
    assert client.post("/patients", json={"full_name": "A One", "uhid": "MRN-1"}).status_code == 201
    r = client.post("/patients", json={"full_name": "A Two", "uhid": "MRN-1"})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "uhid_exists"
    # The same MRN at another hospital is fine.
    actor.user = rec_b
    assert client.post("/patients", json={"full_name": "B One", "uhid": "MRN-1"}).status_code == 201


def test_user_without_assignment_cannot_register(client, db, actor):
    actor.user = make_user(db, "reception")
    r = client.post("/patients", json={"full_name": "Nobody"})
    assert r.status_code == 403
    assert r.json()["detail"]["code"] == "no_facility_assignment"


def test_multi_facility_user_must_choose(client, db, actor):
    a, b, rec_a, _ = _setup(db)
    assign(db, rec_a, b, "reception")
    actor.user = rec_a
    r = client.post("/patients", json={"full_name": "Who Where"})
    assert r.status_code == 422 and r.json()["detail"]["code"] == "facility_required"
    r = client.post("/patients", json={"full_name": "Who Where", "facility_id": str(b.id)})
    assert r.status_code == 201 and r.json()["facility_id"] == str(b.id)


# ---------------------------------------------------------------------------
# Duplicate check
# ---------------------------------------------------------------------------
def test_duplicate_check_exact_and_fuzzy(client, db, actor):
    a, b, rec_a, rec_b = _setup(db)
    actor.user = rec_a
    client.post(
        "/patients",
        json={"full_name": "Ramesh Kumar", "date_of_birth": "1970-05-01", "phone": "+91 98450 12345", "abha_id": "11-1111-1111-1111"},
    )
    client.post("/patients", json={"full_name": "Lakshmi Narayanan", "phone": "9000000000"})

    # Exact ABHA.
    r = client.post("/patients/duplicate-check", json={"abha_id": "11-1111-1111-1111"})
    assert r.status_code == 200
    c = r.json()["candidates"]
    assert c[0]["match"] == "exact_abha" and c[0]["full_name"] == "Ramesh Kumar"

    # Spelling variant + same phone (different formatting) -> likely.
    r = client.post("/patients/duplicate-check", json={"full_name": "Ramesh Kumaar", "phone": "09845012345"})
    c = r.json()["candidates"]
    assert c and c[0]["match"] == "likely"
    assert "Same phone number" in c[0]["reasons"]
    assert c[0]["phone_last4"] == "2345"

    # Reordered name + same DOB -> likely.
    r = client.post("/patients/duplicate-check", json={"full_name": "Kumar Ramesh", "date_of_birth": "1970-05-01"})
    assert r.json()["candidates"][0]["match"] == "likely"

    # Different person, nothing in common -> no candidates.
    r = client.post("/patients/duplicate-check", json={"full_name": "Zubair Ahmed", "date_of_birth": "1990-01-01"})
    assert r.json()["candidates"] == []

    # Another facility's receptionist sees no details, only the ABHA flag.
    actor.user = rec_b
    r = client.post("/patients/duplicate-check", json={"abha_id": "11-1111-1111-1111", "full_name": "Ramesh Kumar"})
    body = r.json()
    assert body["candidates"] == []
    assert body["abha_registered_elsewhere"] is True


def test_duplicate_abha_registration_conflicts(client, db, actor):
    _, _, rec_a, _ = _setup(db)
    actor.user = rec_a
    client.post("/patients", json={"full_name": "P One", "abha_id": "22-2222-2222-2222"})
    r = client.post("/patients", json={"full_name": "P Two", "abha_id": "22-2222-2222-2222"})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "abha_exists"


# ---------------------------------------------------------------------------
# Scoping
# ---------------------------------------------------------------------------
def _patient_at(client, actor, user, name):
    actor.user = user
    return client.post("/patients", json={"full_name": name}).json()


def test_user_cannot_read_another_facilitys_patient(client, db, actor):
    a, b, rec_a, rec_b = _setup(db)
    pa = _patient_at(client, actor, rec_a, "Patient A")
    pb = _patient_at(client, actor, rec_b, "Patient B")

    actor.user = rec_a
    assert client.get(f"/patients/{pa['id']}").status_code == 200
    r = client.get(f"/patients/{pb['id']}")
    assert r.status_code == 404
    assert r.json()["detail"]["code"] == "patient_not_found"
    names = [p["full_name"] for p in client.get("/patients").json()]
    assert names == ["Patient A"]

    # Patient-scoped reads elsewhere are blocked too. A doctor at facility A
    # holds the role for every route below, so the refusal is the scope.
    doc_a = make_user(db, "doctor")
    assign(db, doc_a, a, "doctor")
    actor.user = doc_a
    for path in (
        f"/patients/{pb['id']}/summary",
        f"/patients/{pb['id']}/summary/translated",
        f"/patients/{pb['id']}/summary/plain",
        f"/patients/{pb['id']}/triage",
        f"/patients/{pb['id']}/interactions",
        f"/patients/{pb['id']}/consent",
        f"/patients/{pb['id']}/audit",
        f"/patients/{pb['id']}/consult",
        f"/patients/{pb['id']}/fhir",
        f"/documents?patient_id={pb['id']}",
    ):
        r = client.get(path)
        assert r.status_code == 404, path
        assert r.json()["detail"]["code"] == "patient_not_found", path
    r = client.post(f"/patients/{pb['id']}/summary")
    assert r.status_code == 404 and r.json()["detail"]["code"] == "patient_not_found"


def test_document_of_other_facility_is_hidden(client, db, actor):
    a, b, rec_a, rec_b = _setup(db)
    pb = _patient_at(client, actor, rec_b, "Patient B")
    doc = Document(
        patient_id=uuid.UUID(pb["id"]),
        doc_type=DocumentType.prescription,
        status=DocumentStatus.extracted,
        filename="rx.png",
        storage_key="k",
    )
    db.add(doc)
    db.commit()
    actor.user = rec_a
    assert client.get(f"/documents/{doc.id}").status_code == 404
    actor.user = rec_b
    assert client.get(f"/documents/{doc.id}").status_code == 200


def test_unassigned_user_sees_no_patients(client, db, actor):
    _, _, rec_a, _ = _setup(db)
    _patient_at(client, actor, rec_a, "Patient A")
    actor.user = make_user(db, "doctor")
    assert client.get("/patients").json() == []


def test_patient_without_facility_is_unreachable(client, db, actor):
    _, _, rec_a, _ = _setup(db)
    orphan = Patient(full_name="Orphan")
    db.add(orphan)
    db.commit()
    actor.user = rec_a
    assert client.get(f"/patients/{orphan.id}").status_code == 404


def test_deactivated_assignment_removes_access(client, db, actor):
    a, _, rec_a, _ = _setup(db)
    pa = _patient_at(client, actor, rec_a, "Patient A")
    actor.user = FakeAdmin(make_user(db, "doctor"))
    rows = client.get(f"/staff-assignments?user_id={rec_a.id}").json()
    assert client.delete(f"/staff-assignments/{rows[0]['id']}").status_code == 204
    actor.user = rec_a
    assert client.get(f"/patients/{pa['id']}").status_code == 404


# ---------------------------------------------------------------------------
# Admin front-desk exception: access is allowed but always audited
# ---------------------------------------------------------------------------
def test_admin_front_desk_access_is_audited(client, db, actor):
    from sqlalchemy import select

    from app.db.models import AuditLog

    a, _b, _rec_a, _rec_b = _setup(db)
    dept = make_department(db, a, "GEN", "General OPD")
    base = make_user(db, "doctor")
    admin = FakeAdmin(base)
    actor.user = admin

    # The admin grants itself access to facility A: audited.
    r = client.post(
        "/staff-assignments",
        json={"user_id": str(base.id), "facility_id": str(a.id), "role_context": "admin"},
    )
    assert r.status_code == 201, r.text

    assert client.get(f"/departments/{dept.id}/queue").status_code == 200
    r = client.post("/patients/duplicate-check", json={"full_name": "Meena Rao", "facility_id": str(a.id)})
    assert r.status_code == 200, r.text

    db.expire_all()
    rows = db.execute(select(AuditLog).where(AuditLog.actor_user_id == base.id)).scalars().all()
    kinds = {(str(getattr(r.action, "value", r.action)), r.resource_type) for r in rows}
    assert ("user_role_change", "staff_assignment") in kinds
    assert ("list_patients", "queue") in kinds
    assert ("list_patients", "duplicate_check") in kinds
