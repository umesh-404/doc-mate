"""OpenTelemetry tracing for the API and the worker. Off unless configured.

Tracing starts only when ``OTEL_EXPORTER_OTLP_ENDPOINT`` is set (and
``OTEL_SDK_DISABLED`` is not ``true``). Otherwise nothing is imported beyond
the API package and no instrumentation is installed, so tests pay nothing.

When on, it uses the official instrumentations: FastAPI (server spans named
by route template), SQLAlchemy (one span per statement, bound parameters are
never recorded) and httpx (outgoing calls to the LLM and Sarvam APIs). The
Procrastinate worker has no official instrumentation, so
:func:`job_span_middleware` opens one span per job through Procrastinate's
worker middleware hook.

Spans go to an OTLP/HTTP exporter configured by the standard variables
(``OTEL_EXPORTER_OTLP_ENDPOINT``, ``OTEL_EXPORTER_OTLP_HEADERS``,
``OTEL_SERVICE_NAME``, ``OTEL_RESOURCE_ATTRIBUTES``, ``OTEL_TRACES_SAMPLER``,
...), which the SDK reads itself.

No PHI in spans. Every span passes through :class:`RedactingSpanExporter`
before export: query strings are removed from URLs (patient search takes a
name in ``q``), request and response headers and bodies are never captured,
exception messages and stack traces are dropped (a database error quotes the
row it failed on) and only the exception type is kept, the status
description is cleared, and every remaining string is scrubbed with the same
identifier masks as the logs. The collector masks again before storage
(``deploy/otel/collector.yaml``).
"""

from __future__ import annotations

import logging
import os
from collections.abc import Sequence
from typing import Any

from app.core.logging import scrub_text

logger = logging.getLogger("docmate.telemetry")

#: URL-valued attributes (old and current HTTP semantic conventions).
_URL_KEYS = frozenset({"http.url", "url.full", "http.target"})
#: Attributes that must never leave the process.
_DROP_KEYS = frozenset({"url.query", "http.request.body", "http.response.body"})
_DROP_PREFIXES = (
    "http.request.header.",
    "http.response.header.",
    "db.query.parameter.",
    "messaging.message.body",
)
_EXCEPTION_KEEP = frozenset({"exception.type", "exception.escaped"})
#: Routes that are polled constantly and carry no signal.
DEFAULT_EXCLUDED_URLS = "health,health/live,health/ready"

_enabled = False


def telemetry_configured(environ: Any = None) -> bool:
    env = os.environ if environ is None else environ
    if str(env.get("OTEL_SDK_DISABLED", "")).strip().lower() == "true":
        return False
    return bool(str(env.get("OTEL_EXPORTER_OTLP_ENDPOINT", "")).strip())


def tracing_enabled() -> bool:
    return _enabled


# ---------------------------------------------------------------------------
# Redaction
# ---------------------------------------------------------------------------
def _strip_query(value: str) -> str:
    return value.split("?", 1)[0].split("#", 1)[0]


def redact_attributes(attributes: Any) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in dict(attributes or {}).items():
        if key in _DROP_KEYS or key.startswith(_DROP_PREFIXES):
            continue
        if isinstance(value, str):
            if key in _URL_KEYS:
                value = _strip_query(value)
            value = scrub_text(value)
        elif isinstance(value, (list, tuple)):
            value = tuple(scrub_text(v) if isinstance(v, str) else v for v in value)
        out[key] = value
    return out


def _redact_event(event: Any) -> Any:
    from opentelemetry.sdk.trace import Event

    attrs = event.attributes or {}
    if event.name == "exception":
        kept = {k: v for k, v in attrs.items() if k in _EXCEPTION_KEEP}
    else:
        kept = redact_attributes(attrs)
    return Event(event.name, attributes=kept, timestamp=event.timestamp)


def redact_span(span: Any) -> Any:
    """A copy of a finished span with PHI-prone data removed."""
    from opentelemetry.sdk.trace import ReadableSpan
    from opentelemetry.trace import Status

    return ReadableSpan(
        name=scrub_text(span.name),
        context=span.context,
        parent=span.parent,
        resource=span.resource,
        attributes=redact_attributes(span.attributes),
        events=[_redact_event(e) for e in span.events],
        links=span.links,
        kind=span.kind,
        # The description is often the exception message: keep the code only.
        status=Status(span.status.status_code),
        start_time=span.start_time,
        end_time=span.end_time,
        instrumentation_scope=span.instrumentation_scope,
    )


class RedactingSpanExporter:
    """Wraps a span exporter; every span is redacted before it is exported."""

    def __init__(self, inner: Any) -> None:
        self._inner = inner

    def export(self, spans: Sequence[Any]) -> Any:
        return self._inner.export([redact_span(s) for s in spans])

    def shutdown(self) -> None:
        self._inner.shutdown()

    def force_flush(self, timeout_millis: int = 30000) -> bool:
        flush = getattr(self._inner, "force_flush", None)
        return flush(timeout_millis) if flush else True


# ---------------------------------------------------------------------------
# Log correlation
# ---------------------------------------------------------------------------
def add_trace_context(_logger: Any, _method: str, event_dict: dict[str, Any]) -> dict[str, Any]:
    """structlog processor: add ``trace_id``/``span_id`` of the current span."""
    if not _enabled:
        return event_dict
    from opentelemetry import trace

    ctx = trace.get_current_span().get_span_context()
    if ctx.is_valid:
        event_dict.setdefault("trace_id", format(ctx.trace_id, "032x"))
        event_dict.setdefault("span_id", format(ctx.span_id, "016x"))
    return event_dict


# ---------------------------------------------------------------------------
# Setup
# ---------------------------------------------------------------------------
def build_tracer_provider(exporter: Any = None, *, service_name: str = "docmate-api", batch: bool = True) -> Any:
    """A TracerProvider exporting through :class:`RedactingSpanExporter`.

    ``exporter`` defaults to the OTLP/HTTP exporter, configured from the
    ``OTEL_EXPORTER_OTLP_*`` variables. ``OTEL_SERVICE_NAME`` wins over
    ``service_name``.
    """
    from opentelemetry.sdk.resources import SERVICE_NAME, Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor, SimpleSpanProcessor

    if exporter is None:
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

        exporter = OTLPSpanExporter()
    # Resource.create merges OTEL_RESOURCE_ATTRIBUTES and OTEL_SERVICE_NAME
    # over these defaults.
    resource = Resource.create({SERVICE_NAME: service_name})
    provider = TracerProvider(resource=resource)
    processor = BatchSpanProcessor if batch else SimpleSpanProcessor
    provider.add_span_processor(processor(RedactingSpanExporter(exporter)))
    return provider


def instrument(app: Any = None, *, tracer_provider: Any, engine: Any = None) -> None:
    """Install the FastAPI (if ``app``), SQLAlchemy and httpx instrumentations."""
    from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
    from opentelemetry.instrumentation.sqlalchemy import SQLAlchemyInstrumentor

    global _enabled
    if app is not None:
        from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor

        FastAPIInstrumentor.instrument_app(
            app,
            tracer_provider=tracer_provider,
            excluded_urls=os.environ.get("OTEL_PYTHON_FASTAPI_EXCLUDED_URLS") or DEFAULT_EXCLUDED_URLS,
            # Per-message receive/send spans add noise and nothing useful.
            exclude_spans=["receive", "send"],
        )
    if engine is not None:
        SQLAlchemyInstrumentor().instrument(engine=engine, tracer_provider=tracer_provider)
    HTTPXClientInstrumentor().instrument(tracer_provider=tracer_provider)
    _enabled = True


def uninstrument(app: Any = None) -> None:
    """Undo :func:`instrument` (tests)."""
    from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
    from opentelemetry.instrumentation.sqlalchemy import SQLAlchemyInstrumentor

    global _enabled
    if app is not None:
        from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor

        FastAPIInstrumentor.uninstrument_app(app)
    SQLAlchemyInstrumentor().uninstrument()
    HTTPXClientInstrumentor().uninstrument()
    _enabled = False


def setup_tracing(app: Any = None, *, service_name: str) -> bool:
    """Turn tracing on for this process if the environment asks for it."""
    if not telemetry_configured():
        return False
    from opentelemetry import trace

    from app.db.session import get_engine

    provider = build_tracer_provider(service_name=service_name)
    trace.set_tracer_provider(provider)
    # get_engine() builds the engine without connecting.
    instrument(app, tracer_provider=provider, engine=get_engine())
    logger.info("tracing on: OTLP/HTTP export")
    return True


# ---------------------------------------------------------------------------
# Procrastinate worker
# ---------------------------------------------------------------------------
async def job_span_middleware(call_next: Any, context: Any, worker: Any) -> Any:
    """Procrastinate worker middleware: one CONSUMER span per job.

    Only the task name, queue, job id and attempt number are recorded, never
    the task arguments. Sync tasks run in a thread with a copy of the current
    context, so their SQLAlchemy and httpx spans are children of this one.
    """
    from opentelemetry import trace
    from opentelemetry.trace import SpanKind, Status, StatusCode

    job = context.job
    tracer = trace.get_tracer("app.workers")
    with tracer.start_as_current_span(
        f"procrastinate.job {job.task_name}",
        kind=SpanKind.CONSUMER,
        record_exception=False,
        set_status_on_exception=False,
        attributes={
            "messaging.system": "procrastinate",
            "messaging.destination.name": job.queue,
            "messaging.message.id": str(job.id),
            "procrastinate.task": job.task_name,
            "procrastinate.attempts": int(job.attempts or 0),
        },
    ) as span:
        try:
            return await call_next()
        except BaseException as exc:
            span.set_attribute("error.type", type(exc).__name__)
            span.set_status(Status(StatusCode.ERROR))
            raise
