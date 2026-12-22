"""Doc-mate FastAPI application entrypoint.

Wires logging, middleware, the app lifespan and all routers. No database
connection is opened at import time; ``GET /health/ready`` is what probes the
database. With ``ENVIRONMENT=production`` the lifespan refuses to start on an
unsafe configuration (see :func:`app.core.config.assert_safe_for_environment`)
and the interactive API docs are disabled.
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from functools import lru_cache
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app.api import (
    admin,
    auth,
    compliance,
    consult,
    data_rights,
    display,
    documents,
    evaluation,
    feedback,
    governance,
    hospitals,
    interop,
    language,
    observations,
    patients,
    queue,
    safety,
    search,
    summaries,
    surveillance,
    triage,
    users,
    visits,
    voice,
)
from app.core.config import assert_safe_for_environment, settings
from app.core.logging import configure_logging
from app.core.middleware import (
    BodySizeLimitMiddleware,
    CSRFMiddleware,
    RequestContextMiddleware,
)
from app.core.telemetry import setup_tracing
from app.governance.audit import AuditWriteError

configure_logging()
logger = logging.getLogger("docmate")


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Refuse to boot an unsafe production config (raises -> uvicorn exits).
    assert_safe_for_environment(settings)
    # Startup stays side-effect free otherwise (no DB calls) so boot never blocks.
    logger.info("Starting %s (%s)", settings.app_name, settings.environment_name)
    yield
    logger.info("Shutting down %s", settings.app_name)


_docs_enabled = not settings.is_production

app = FastAPI(
    title=settings.app_name,
    version="0.2.0",
    description="AI-assisted patient-context engine for high-volume hospitals.",
    lifespan=lifespan,
    docs_url="/docs" if _docs_enabled else None,
    redoc_url="/redoc" if _docs_enabled else None,
    openapi_url="/openapi.json" if _docs_enabled else None,
)

# Middleware: the last added is the outermost. Request flow:
# RequestContext -> BodySizeLimit -> CORS -> CSRF -> routes. CORS wraps CSRF
# so a CSRF refusal still carries CORS headers the browser can read.
app.add_middleware(CSRFMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins_list,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-CSRF-Token", "X-Request-ID"],
    expose_headers=["X-Request-ID", "Retry-After", "X-Total-Count"],
)
app.add_middleware(BodySizeLimitMiddleware)
app.add_middleware(RequestContextMiddleware)

# OpenTelemetry: off unless OTEL_EXPORTER_OTLP_ENDPOINT is set. The tracing
# middleware wraps everything above, so request logs carry the trace id.
setup_tracing(app, service_name="docmate-api")


@app.exception_handler(AuditWriteError)
async def _audit_failure(request: Request, exc: AuditWriteError) -> JSONResponse:
    # Fail closed: the action did not happen, and nothing is disclosed.
    return JSONResponse(
        status_code=500,
        content={
            "detail": {
                "code": "audit_unavailable",
                "message": "The request could not be recorded and was not completed",
            }
        },
    )


app.include_router(auth.router)
app.include_router(admin.router)
app.include_router(patients.router)
app.include_router(documents.router)
app.include_router(summaries.router)
app.include_router(users.router)
# Enhancement routers (Contract v2): clinical safety, interoperability,
# multilingual summaries, and voice intake.
app.include_router(safety.router)
app.include_router(interop.router)
app.include_router(language.router)
app.include_router(voice.router)
# Contract v3: governance (consent + audit), quality evaluation, OPD triage,
# ambient consultation notes, and anonymized public-health surveillance.
app.include_router(governance.router)
app.include_router(evaluation.router)
app.include_router(triage.router)
app.include_router(consult.router)
app.include_router(surveillance.router)
# Semantic search over the pgvector chunk index (patient-scoped).
app.include_router(search.router)


# --- platform: hospital model, OPD visits/queue, job + review routes --------
app.include_router(hospitals.router)
app.include_router(visits.router)
app.include_router(queue.router)
# Wave 2: observation series, summary feedback, waiting-room display tokens.
app.include_router(observations.router)
app.include_router(feedback.router)
app.include_router(display.router)
app.include_router(data_rights.router)
app.include_router(compliance.router)
# ---------------------------------------------------------------------------


@app.get("/", tags=["meta"])
def root() -> dict[str, str]:
    return {"service": settings.app_name, "status": "running"}


@app.get("/health", tags=["meta"])
def health() -> dict[str, str]:
    """Legacy liveness check (kept for existing probes)."""
    return {"status": "ok"}


@app.get("/health/live", tags=["meta"])
def health_live() -> dict[str, str]:
    """The process is up. Touches no dependency."""
    return {"status": "ok"}


@lru_cache
def _alembic_heads() -> frozenset[str]:
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    # Read alembic.ini so extra version locations (the job queue's own
    # migration branch) are part of the head set.
    root = Path(__file__).resolve().parent.parent
    cfg = Config(str(root / "alembic.ini"))
    cfg.set_main_option("script_location", str(root / "alembic"))
    return frozenset(ScriptDirectory.from_config(cfg).get_heads())


@app.get("/health/ready", tags=["meta"])
def health_ready() -> JSONResponse:
    """Ready to serve: the database answers and the schema is at Alembic head.

    503 otherwise. The body names which check failed, never connection details.
    """
    from app.db.session import get_engine

    checks: dict[str, str] = {}
    try:
        with get_engine().connect() as conn:
            conn.execute(text("SELECT 1"))
            checks["database"] = "ok"
            try:
                current = {
                    row[0] for row in conn.execute(text("SELECT version_num FROM alembic_version"))
                }
                checks["migrations"] = "ok" if current == set(_alembic_heads()) else "behind"
            except Exception:  # noqa: BLE001 - table missing on an unmigrated DB
                checks["migrations"] = "missing"
    except Exception:  # noqa: BLE001
        checks["database"] = "unreachable"
        checks.setdefault("migrations", "unknown")
    ready = all(v == "ok" for v in checks.values())
    return JSONResponse(
        status_code=200 if ready else 503,
        content={"status": "ok" if ready else "unavailable", "checks": checks},
    )
