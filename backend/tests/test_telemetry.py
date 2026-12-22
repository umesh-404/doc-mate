"""OpenTelemetry: off by default, no PHI in spans, trace ids in the logs."""

from __future__ import annotations

import asyncio
import io
import json
import logging
from types import SimpleNamespace

import pytest
from opentelemetry import trace
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from app.core import telemetry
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

NAME = "Zebulon Quixote"
PHONE = "9876543210"


def test_off_unless_an_endpoint_is_set(monkeypatch):
    assert telemetry.telemetry_configured({}) is False
    assert telemetry.telemetry_configured({"OTEL_EXPORTER_OTLP_ENDPOINT": "  "}) is False
    assert telemetry.telemetry_configured({"OTEL_EXPORTER_OTLP_ENDPOINT": "http://c:4318"}) is True
    assert (
        telemetry.telemetry_configured(
            {"OTEL_EXPORTER_OTLP_ENDPOINT": "http://c:4318", "OTEL_SDK_DISABLED": "true"}
        )
        is False
    )
    monkeypatch.delenv("OTEL_EXPORTER_OTLP_ENDPOINT", raising=False)
    assert telemetry.setup_tracing(None, service_name="x") is False
    assert telemetry.tracing_enabled() is False
    # The app under test was imported without the variable: not instrumented.
    from app.main import app

    assert not getattr(app, "_is_instrumented_by_opentelemetry", False)


def test_redaction_rules():
    attrs = telemetry.redact_attributes(
        {
            "http.url": f"http://api/patients?q={NAME}",
            "url.full": "https://api/x?token=abc",
            "http.target": "/patients?q=Zeb",
            "url.query": "q=Zeb",
            "http.request.header.cookie": ("dm_access=secret",),
            "http.route": "/patients",
            "note": f"call {PHONE}",
            "http.status_code": 200,
        }
    )
    assert attrs["http.url"] == "http://api/patients"
    assert attrs["url.full"] == "https://api/x"
    assert attrs["http.target"] == "/patients"
    assert "url.query" not in attrs and "http.request.header.cookie" not in attrs
    assert PHONE not in attrs["note"]
    assert attrs["http.status_code"] == 200 and attrs["http.route"] == "/patients"


@pytest.fixture()
def spans(client, engine):
    from app.main import app

    exporter = InMemorySpanExporter()
    provider = telemetry.build_tracer_provider(exporter, batch=False)
    telemetry.instrument(app, tracer_provider=provider, engine=engine)
    app.middleware_stack = None  # rebuilt with the tracing middleware
    try:
        yield exporter
    finally:
        telemetry.uninstrument(app)
        provider.shutdown()


def _all_strings(span) -> list[str]:
    out = [span.name, str(span.status.description or "")]
    for value in (span.attributes or {}).values():
        out.extend(str(v) for v in (value if isinstance(value, tuple) else (value,)))
    for event in span.events:
        out.append(event.name)
        out.extend(str(v) for v in (event.attributes or {}).values())
    return out


def test_patient_routes_put_no_patient_name_in_spans(client, db, actor, spans):
    fac = make_facility(db)
    rec = make_user(db, "reception")
    assign(db, rec, fac, "reception")
    actor.user = rec

    created = client.post("/patients", json={"full_name": NAME, "age": 61, "phone": PHONE})
    assert created.status_code == 201, created.text
    pid = created.json()["id"]
    assert client.get("/patients", params={"q": NAME}).status_code == 200
    assert client.get(f"/patients/{pid}").status_code == 200
    # A failing write: the error must not carry the row into a span either.
    client.post("/patients", json={"full_name": NAME, "abha_id": "91-1111-2222-3333"})
    client.post("/patients", json={"full_name": NAME, "abha_id": "91-1111-2222-3333"})
    files = {"file": ("x.png", io.BytesIO(b"\x89PNG\r\n\x1a\n" + b"\x00" * 64), "image/png")}
    client.post("/documents", data={"patient_id": pid, "doc_type": "prescription"}, files=files)

    finished = spans.get_finished_spans()
    names = {s.name for s in finished}
    # Server spans are named by route template, never by the concrete path.
    assert "GET /patients/{patient_id}" in names, names
    assert "GET /patients" in names
    assert any(s.attributes.get("db.system") or s.attributes.get("db.system.name") for s in finished)
    texts = [t for s in finished for t in _all_strings(s)]
    for needle in (NAME, "Zebulon", "Quixote", PHONE):
        assert not any(needle.lower() in t.lower() for t in texts), needle
    assert not any("q=" in t for t in texts)


def test_log_lines_carry_the_trace_id(monkeypatch, capsys):
    from app.core.logging import configure_logging

    provider = telemetry.build_tracer_provider(InMemorySpanExporter(), batch=False)
    monkeypatch.setattr(telemetry, "_enabled", True)
    configure_logging(fmt="json", force=True)
    try:
        with provider.get_tracer("test").start_as_current_span("unit") as span:
            logging.getLogger("docmate.test").info("inside a span")
        logging.getLogger("docmate.test").info("outside any span")
    finally:
        configure_logging(force=True)
        provider.shutdown()
    lines = {json.loads(ln)["event"]: json.loads(ln) for ln in capsys.readouterr().out.splitlines() if ln.startswith("{")}
    ctx = span.get_span_context()
    assert lines["inside a span"]["trace_id"] == format(ctx.trace_id, "032x")
    assert lines["inside a span"]["span_id"] == format(ctx.span_id, "016x")
    assert "trace_id" not in lines["outside any span"]


def test_log_lines_carry_the_trace_id_of_a_request(client, db, actor, spans, capsys):
    from app.core.logging import configure_logging

    configure_logging(fmt="json", force=True)
    try:
        fac = make_facility(db)
        rec = make_user(db, "reception")
        assign(db, rec, fac, "reception")
        actor.user = rec
        assert client.get("/patients").status_code == 200
    finally:
        configure_logging(force=True)
    access = [
        json.loads(ln)
        for ln in capsys.readouterr().out.splitlines()
        if ln.startswith("{") and '"docmate.access"' in ln
    ]
    assert access and access[-1]["route"] == "/patients"
    server = [s for s in spans.get_finished_spans() if s.name == "GET /patients"][-1]
    assert access[-1]["trace_id"] == format(server.context.trace_id, "032x")


def test_worker_job_span_records_no_arguments():
    exporter = InMemorySpanExporter()
    provider = telemetry.build_tracer_provider(exporter, batch=False)
    previous = trace._TRACER_PROVIDER  # noqa: SLF001 - restore after the test
    trace._TRACER_PROVIDER = provider  # noqa: SLF001
    try:
        job = SimpleNamespace(
            task_name="ingest_document", queue="ocr", id=42, attempts=1,
            task_kwargs={"document_id": "d1", "note": NAME},
        )

        async def call_next():
            return "ok"

        async def failing():
            raise ValueError(f"row for {NAME}")

        ctx = SimpleNamespace(job=job)
        assert asyncio.run(telemetry.job_span_middleware(call_next, ctx, None)) == "ok"
        with pytest.raises(ValueError):
            asyncio.run(telemetry.job_span_middleware(failing, ctx, None))
    finally:
        trace._TRACER_PROVIDER = previous  # noqa: SLF001
        provider.shutdown()
    ok, failed = exporter.get_finished_spans()
    assert ok.name == "procrastinate.job ingest_document"
    assert ok.attributes["messaging.destination.name"] == "ocr"
    assert ok.attributes["procrastinate.attempts"] == 1
    assert failed.attributes["error.type"] == "ValueError"
    for span in (ok, failed):
        assert not any(NAME in t for t in _all_strings(span))
