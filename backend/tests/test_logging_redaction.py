"""PHI must never reach the logs.

Runs real requests that carry a patient's name, phone, ABHA id and free text
through the full app (JSON logging on) and asserts none of it appears in any
emitted log line, while request ids do.
"""

from __future__ import annotations

import io
import json
import logging

import pytest

from app.core import logging as dm_logging
from tests.conftest import bearer_for

NAME = "Savitri Raghunathan"
PHONE = "9123456780"
ABHA = "91-4321-8765-0987"
ABHA_DIGITS = "91432187650987"
FREE_TEXT = "severe chest pain radiating to left arm since Tuesday"
EMAIL = "savitri.r@example.in"


@pytest.fixture()
def captured_logs(security_settings):
    dm_logging.configure_logging(fmt="json", level="DEBUG", force=True)
    stream = io.StringIO()
    root = logging.getLogger()
    handler = root.handlers[0]
    original_stream = handler.setStream(stream)
    try:
        yield stream
    finally:
        handler.setStream(original_stream)
        dm_logging.configure_logging(force=True)


def _lines(stream) -> list[dict]:
    out = []
    for line in stream.getvalue().splitlines():
        line = line.strip()
        if line:
            out.append(json.loads(line))
    return out


def test_redact_event_keeps_only_allow_listed_keys():
    event = {
        "event": f"patient {NAME} phone {PHONE} abha {ABHA}",
        "patient_id": "0b5c...",
        "patient_name": NAME,
        "phone": PHONE,
        "note": FREE_TEXT,
        "status": 200,
    }
    out = dm_logging.redact_event(None, "info", dict(event))
    assert set(out) == {"event", "patient_id", "status", "redacted_keys"}
    assert out["redacted_keys"] == 3
    assert PHONE not in out["event"] and ABHA not in out["event"]


@pytest.mark.parametrize(
    "raw",
    [PHONE, "+91 91234 56780", ABHA, ABHA_DIGITS, "1234 5678 9012", EMAIL, "ravi@abdm"],
)
def test_scrubber_masks_identifiers(raw):
    assert raw not in dm_logging.scrub_text(f"value={raw} end")


def test_exception_messages_are_not_logged(captured_logs):
    log = logging.getLogger("docmate.test")
    try:
        raise ValueError(f"duplicate key for {NAME} {PHONE}")
    except ValueError:
        log.exception("insert failed")
    lines = _lines(captured_logs)
    blob = captured_logs.getvalue()
    assert NAME not in blob and PHONE not in blob
    assert lines[-1]["exc_type"] == "ValueError"
    assert "test_logging_redaction.py" in lines[-1]["exc_where"]


def test_stdlib_extra_fields_are_dropped(captured_logs):
    logging.getLogger("docmate.test").info("hello", extra={"patient_name": NAME, "note": FREE_TEXT})
    blob = captured_logs.getvalue()
    assert NAME not in blob and FREE_TEXT not in blob


def test_full_request_cycle_leaks_no_phi(client, make_user, db, captured_logs):
    reception = make_user("reception")
    doctor = make_user("doctor")
    created = client.post(
        "/patients",
        json={"full_name": NAME, "phone": PHONE, "abha_id": ABHA, "age": 61, "sex": "F"},
        headers=bearer_for(reception),
    )
    assert created.status_code == 201, created.text
    pid = created.json()["id"]
    client.get(f"/abha/lookup?abha_id={ABHA}", headers=bearer_for(reception))
    client.get(f"/patients/{pid}", headers=bearer_for(doctor))
    client.post(f"/patients/{pid}/search", json={"query": FREE_TEXT}, headers=bearer_for(doctor))
    # A duplicate ABHA (IntegrityError carries the row's values) must not leak either.
    client.post(
        "/patients",
        json={"full_name": NAME, "phone": PHONE, "abha_id": ABHA},
        headers=bearer_for(reception),
    )
    client.post("/auth/login", json={"email": EMAIL, "password": FREE_TEXT})

    blob = captured_logs.getvalue()
    lines = _lines(captured_logs)
    assert lines, "expected log output"
    for secret in (NAME, "Savitri", PHONE, ABHA, ABHA_DIGITS, FREE_TEXT, EMAIL):
        assert secret not in blob, f"{secret!r} leaked into logs"
    access = [entry for entry in lines if entry.get("logger") == "docmate.access"]
    assert access and all(entry.get("request_id") for entry in access)
    assert any(entry.get("route") == "/patients/{patient_id}" for entry in access)
    for line in lines:
        assert set(line) <= dm_logging.ALLOWED_KEYS
