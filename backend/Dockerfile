# syntax=docker/dockerfile:1
# =============================================================================
# Doc-mate backend images
# =============================================================================
# One Dockerfile, two runtime targets built from the same dependency layer:
#
#   api     FastAPI under uvicorn. Small: no OCR system libraries.
#   worker  Job worker (`python -m app.worker`). Adds Tesseract with the Indic
#           language packs, so OCR work never bloats the API image.
#
#   docker build --target api    -t docmate-api    backend/
#   docker build --target worker -t docmate-worker backend/
#
# Both run as an unprivileged user (uid 10001) and are designed for a
# read-only root filesystem: the only writable path they need is /tmp, which
# compose mounts as tmpfs. No secrets are baked in; all configuration arrives
# as environment variables at runtime.
# -----------------------------------------------------------------------------

# python:3.12.16-slim-trixie (Debian 13). Bump tag and digest together.
ARG PYTHON_IMAGE=python:3.12.16-slim-trixie@sha256:d348349087e79cfc52b4a3eda389c62ff9cee8f71f01cafb9e0f4e3e7eb70c14

# ----------------------------- builder ---------------------------------------
FROM ${PYTHON_IMAGE} AS builder

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# Compilers are only needed if a dependency has no wheel for this platform.
# They stay in this stage and never reach a runtime image.
# hadolint ignore=DL3008
RUN apt-get update \
    && apt-get install -y --no-install-recommends build-essential \
    && rm -rf /var/lib/apt/lists/*

RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

WORKDIR /build
COPY requirements.txt .
# Test-only tooling is removed (it has no place in a runtime image), then the
# venv is byte-compiled once so a read-only runtime never writes .pyc files.
RUN pip install --no-compile -r requirements.txt \
    && pip uninstall -y pytest pluggy iniconfig \
    && python -m compileall -q /opt/venv

# ----------------------------- runtime base ----------------------------------
FROM ${PYTHON_IMAGE} AS runtime-base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/opt/venv/bin:$PATH" \
    # Anything that insists on a writable home or cache dir gets tmpfs.
    HOME=/tmp \
    XDG_CACHE_HOME=/tmp/.cache

RUN groupadd --system --gid 10001 app \
    && useradd --system --uid 10001 --gid app --home-dir /nonexistent --shell /usr/sbin/nologin app

COPY --from=builder /opt/venv /opt/venv

WORKDIR /app
# Only what the processes need at runtime. Tests, seeders and dev scripts are
# excluded by .dockerignore and by this explicit list.
COPY --chown=root:root app ./app
COPY --chown=root:root alembic ./alembic
COPY --chown=root:root alembic.ini ./alembic.ini
RUN python -m compileall -q /app/app /app/alembic

# ----------------------------- api -------------------------------------------
FROM runtime-base AS api

USER 10001:10001
EXPOSE 8000

# Liveness only (no dependencies). The probe also reports unhealthy while a
# drain marker exists, so a zero-downtime rollout can take the old container
# out of the proxy pool before stopping it (see deploy/deploy.sh).
HEALTHCHECK --interval=10s --timeout=4s --start-period=30s --retries=3 \
    CMD ["python", "-c", "import os,sys,urllib.request; os.path.exists('/tmp/drain') and sys.exit(1); sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health/live', timeout=3).status == 200 else 1)"]

# Exec form: uvicorn is PID 1 and receives SIGTERM directly.
# --workers defaults to $WEB_CONCURRENCY; trusted proxy IPs come from
# $FORWARDED_ALLOW_IPS (set in compose to the Caddy address, never '*').
CMD ["uvicorn", "app.main:app", \
     "--host", "0.0.0.0", "--port", "8000", \
     "--proxy-headers", \
     "--no-server-header", \
     "--no-access-log", \
     "--timeout-keep-alive", "75", \
     "--timeout-graceful-shutdown", "25"]

# ----------------------------- worker ----------------------------------------
FROM runtime-base AS worker

# Tesseract OCR with English plus the Indic scripts used in Indian hospital
# paperwork. Debian package names: tesseract-ocr-<ISO 639-2/3 code>.
# hadolint ignore=DL3008
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        tesseract-ocr \
        tesseract-ocr-eng \
        tesseract-ocr-hin \
        tesseract-ocr-tel \
        tesseract-ocr-tam \
        tesseract-ocr-kan \
        tesseract-ocr-mal \
        tesseract-ocr-mar \
        tesseract-ocr-ben \
        tesseract-ocr-guj \
        tesseract-ocr-pan \
        tesseract-ocr-ori \
        tesseract-ocr-urd \
    && rm -rf /var/lib/apt/lists/* \
    && tesseract --list-langs

USER 10001:10001

# The job worker has no HTTP port. Container health is judged from queue
# metrics (job age / backlog alerts), not from a probe.
HEALTHCHECK NONE

CMD ["python", "-m", "app.worker"]
