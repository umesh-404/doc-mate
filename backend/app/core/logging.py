"""Structured logging with a PHI redaction filter.

Every log line (application, uvicorn, SQLAlchemy, LiteLLM) goes through one
stdlib root handler whose formatter is a structlog ``ProcessorFormatter``. The
processor chain ends in :func:`redact_event`, which enforces two rules:

1. **Allow-listed keys only.** A structured field survives only if its key is
   in :data:`ALLOWED_KEYS` (ids, enums, counts, timings). Anything else is
   dropped and counted in ``redacted_keys``. Patient names, phone numbers,
   ABHA ids and free text therefore cannot ride along as extra fields.
2. **The message is scrubbed.** Digit runs that look like phone numbers, ABHA
   numbers or Aadhaar numbers, ABHA addresses and email addresses are masked,
   and the string is truncated. Exception *messages* are never rendered (a
   SQLAlchemy ``IntegrityError`` quotes the row it failed to insert); only the
   exception type and the code location are kept.

Request ids are bound per request by :class:`app.core.middleware.RequestContextMiddleware`
through ``structlog.contextvars``. With tracing on (app.core.telemetry) each
line also carries the ``trace_id`` and ``span_id`` of the current span.
"""

from __future__ import annotations

import logging
import re
import sys
from typing import Any

import structlog

#: Structured keys that may appear in a log line. Values must be ids, enums,
#: numbers or short codes, never patient content.
ALLOWED_KEYS: frozenset[str] = frozenset(
    {
        "event",
        "level",
        "logger",
        "timestamp",
        "request_id",
        "method",
        "route",
        "status",
        "duration_ms",
        "user_id",
        "role",
        "patient_id",
        "document_id",
        "note_id",
        "session_id",
        "action",
        "outcome",
        "code",
        "reason",
        "count",
        "mode",
        "environment",
        "exc_type",
        "exc_where",
        "redacted_keys",
        "scan",
        "size_bytes",
        "kind",
        "limit",
        "retry_after",
        # OpenTelemetry correlation (app.core.telemetry), hex ids only.
        "trace_id",
        "span_id",
    }
)

#: Longest message kept; longer ones are truncated.
MAX_EVENT_CHARS = 500

_SCRUBBERS: tuple[tuple[re.Pattern[str], str], ...] = (
    # Email addresses and ABHA addresses (name@abdm, name@sbx).
    (re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+"), "[email]"),
    # ABHA number, with or without separators: 14 digits (xx-xxxx-xxxx-xxxx).
    (re.compile(r"\b\d{2}[- ]?\d{4}[- ]?\d{4}[- ]?\d{4}\b"), "[abha]"),
    # Aadhaar: 12 digits, optionally grouped 4-4-4.
    (re.compile(r"\b\d{4}[- ]?\d{4}[- ]?\d{4}\b"), "[aadhaar]"),
    # Indian mobile numbers, optional +91 / 0 prefix.
    (re.compile(r"(?:\+?91[- ]?|\b0)?\b[6-9]\d{4}[- ]?\d{5}\b"), "[phone]"),
    # Any other long digit run (MRNs, landlines).
    (re.compile(r"\b\d{8,}\b"), "[number]"),
)


def scrub_text(text: str) -> str:
    """Mask identifier-shaped substrings and cap the length."""
    out = str(text)
    for pattern, repl in _SCRUBBERS:
        out = pattern.sub(repl, out)
    if len(out) > MAX_EVENT_CHARS:
        out = out[:MAX_EVENT_CHARS] + "...[truncated]"
    return out


def _safe_value(value: Any) -> Any:
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return scrub_text(str(value))[:128]


def _exception_summary(exc_info: Any) -> dict[str, str] | None:
    if not exc_info:
        return None
    if exc_info is True:
        exc_info = sys.exc_info()
    if isinstance(exc_info, BaseException):
        exc_info = (type(exc_info), exc_info, exc_info.__traceback__)
    try:
        etype, _evalue, tb = exc_info
    except (TypeError, ValueError):
        return None
    if etype is None:
        return None
    where = ""
    while tb is not None:
        frame = tb.tb_frame
        where = f"{frame.f_code.co_filename.rsplit('/', 1)[-1]}:{tb.tb_lineno}:{frame.f_code.co_name}"
        tb = tb.tb_next
    return {"exc_type": getattr(etype, "__name__", str(etype)), "exc_where": where}


def redact_event(_logger: Any, _method: str, event_dict: dict[str, Any]) -> dict[str, Any]:
    """structlog processor: keep allow-listed keys, scrub the message.

    Must run before any renderer. Exception info is reduced to type + location.
    """
    exc = _exception_summary(event_dict.pop("exc_info", None))
    event_dict.pop("stack_info", None)
    event_dict.pop("exception", None)
    out: dict[str, Any] = {}
    dropped: list[str] = []
    for key, value in event_dict.items():
        if key.startswith("_"):
            continue  # structlog internals (_record, _from_structlog)
        if key in ALLOWED_KEYS:
            out[key] = scrub_text(value) if key == "event" else _safe_value(value)
        else:
            dropped.append(key)
    if exc:
        out.update(exc)
    if dropped:
        out["redacted_keys"] = len(dropped)
    return out


_configured = False


def configure_logging(*, fmt: str | None = None, level: str | None = None, force: bool = False) -> None:
    """Install the JSON/console formatter on the root logger (idempotent)."""
    global _configured
    if _configured and not force:
        return
    from app.core.config import settings

    fmt = (fmt or settings.log_format_name).lower()
    level_name = (level or settings.log_level or "INFO").upper()

    from app.core.telemetry import add_trace_context

    shared: list[Any] = [
        structlog.contextvars.merge_contextvars,
        # trace_id/span_id of the current span; a no-op while tracing is off.
        add_trace_context,
        structlog.stdlib.add_log_level,
        structlog.stdlib.add_logger_name,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
    ]
    renderer: Any = (
        structlog.processors.JSONRenderer()
        if fmt == "json"
        else structlog.dev.ConsoleRenderer(colors=False)
    )
    formatter = structlog.stdlib.ProcessorFormatter(
        # stdlib records: ProcessorFormatter interpolates ``%s`` args itself
        # (use_get_message), before redact_event scrubs the result.
        foreign_pre_chain=shared,
        processors=[
            # Drops every non-allow-listed key, including structlog's
            # _record/_from_structlog meta keys.
            redact_event,
            renderer,
        ],
    )
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(formatter)
    handler.set_name("docmate")

    root = logging.getLogger()
    for existing in list(root.handlers):
        root.removeHandler(existing)
    root.addHandler(handler)
    root.setLevel(level_name)

    # Uvicorn installs its own handlers; route them through ours. Its access
    # log prints raw paths and query strings (which can hold ABHA ids), so it
    # is silenced in favour of the route-template access log in middleware.
    for name in ("uvicorn", "uvicorn.error"):
        lg = logging.getLogger(name)
        lg.handlers = []
        lg.propagate = True
    access = logging.getLogger("uvicorn.access")
    access.handlers = []
    access.propagate = False
    access.disabled = True
    # Chatty third-party loggers that can echo payloads at DEBUG/INFO.
    for name in ("LiteLLM", "litellm", "httpx", "httpx2", "httpcore", "botocore", "boto3", "sqlalchemy.engine"):
        logging.getLogger(name).setLevel(logging.WARNING)

    structlog.configure(
        processors=[
            *shared,
            structlog.stdlib.ProcessorFormatter.wrap_for_formatter,
        ],
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
        cache_logger_on_first_use=True,
    )
    _configured = True


def get_logger(name: str = "docmate") -> Any:
    return structlog.get_logger(name)
