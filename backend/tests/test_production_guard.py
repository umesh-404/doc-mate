"""Production settings guard, stub-mode safety, docs toggle, health probes,
demo-seed refusal."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from app.core.config import (
    DEFAULT_JWT_SECRET,
    ProductionConfigError,
    Settings,
    assert_safe_for_environment,
    production_config_problems,
    refuse_demo_seeding,
)

BACKEND = Path(__file__).resolve().parents[1]

SAFE = dict(
    environment="production",
    jwt_secret="s" * 48,
    s3_access_key="prod-access-key",
    s3_secret_key="prod-secret-key-value",
    llm_provider="vertex_ai",
    vertex_project="docmate-prod",
    vertex_use_adc=True,
    vertex_ml_processing="provisioned_throughput",
    allow_stub=False,
    consent_enforcement="enforce",
    cors_origins="https://opd.hospital.example",
    clamav_host="clamav",
    mfa_encryption_key="k" * 44,
)


def _settings(monkeypatch, **overrides) -> Settings:
    # Start from a clean environment: CI sets e.g. UPLOAD_SCAN=off for the
    # whole job, which would hide the guard's checks from these tests.
    for name in ("UPLOAD_SCAN", "CLAMAV_HOST", "CLAMAV_PORT"):
        monkeypatch.delenv(name, raising=False)
    values = {**SAFE, **overrides}
    return Settings(_env_file=None, **values)


def test_safe_production_config_passes(monkeypatch):
    cfg = _settings(monkeypatch)
    assert production_config_problems(cfg) == []
    assert_safe_for_environment(cfg)
    assert cfg.llm_stub_mode is False
    assert cfg.cookies_secure is True
    assert cfg.log_format_name == "json"


@pytest.mark.parametrize(
    "overrides,needle",
    [
        ({"jwt_secret": DEFAULT_JWT_SECRET}, "JWT_SECRET"),
        ({"jwt_secret": "short-secret"}, "JWT_SECRET"),
        ({"s3_access_key": "minioadmin"}, "S3_"),
        ({"s3_secret_key": "minioadmin"}, "S3_"),
        ({"allow_stub": True}, "ALLOW_STUB"),
        ({"llm_provider": None}, "stub mode"),
        ({"llm_provider": "stub"}, "stub mode"),
        ({"consent_enforcement": "audit_only"}, "CONSENT_ENFORCEMENT"),
        ({"cors_origins": "https://a.example,*"}, "CORS_ORIGINS"),
        ({"clamav_host": None}, "CLAMAV_HOST"),
        ({"mfa_encryption_key": None}, "MFA_ENCRYPTION_KEY"),
        ({"cookie_secure": False}, "COOKIE_SECURE"),
        ({"jwt_previous_keys": "old:short"}, "JWT_PREVIOUS_KEYS"),
        ({"data_residency": "none"}, "DATA_RESIDENCY"),
        ({"vertex_ml_processing": "unconfirmed"}, "VERTEX_ML_PROCESSING"),
        ({"vertex_location": "us-central1"}, "VERTEX_LOCATION"),
        ({"llm_provider": "openai"}, "no India data-residency"),
    ],
)
def test_unsafe_production_config_is_refused(monkeypatch, overrides, needle):
    cfg = _settings(monkeypatch, **overrides)
    with pytest.raises(ProductionConfigError) as info:
        assert_safe_for_environment(cfg)
    assert needle in str(info.value)
    # Secrets are never echoed in the error.
    assert "s" * 48 not in str(info.value)


def test_missing_credentials_means_stub_would_activate(monkeypatch):
    monkeypatch.delenv("GOOGLE_APPLICATION_CREDENTIALS", raising=False)
    cfg = Settings(_env_file=None, **{**SAFE, "vertex_use_adc": False})
    assert cfg.llm_stub_mode is False  # never silently on in production
    assert any("stub mode" in p for p in production_config_problems(cfg))


def test_upload_scan_off_is_an_explicit_opt_out(monkeypatch):
    cfg = _settings(monkeypatch, clamav_host=None, upload_scan="off")
    assert production_config_problems(cfg) == []


def test_all_problems_are_reported_at_once(monkeypatch):
    for name in ("UPLOAD_SCAN", "CLAMAV_HOST", "CLAMAV_PORT"):
        monkeypatch.delenv(name, raising=False)
    cfg = Settings(_env_file=None, environment="production")
    problems = production_config_problems(cfg)
    assert len(problems) >= 6


def test_non_production_environments_are_not_blocked():
    for env in ("local", "development", "test", "staging"):
        assert_safe_for_environment(Settings(_env_file=None, environment=env))


def test_unknown_environment_is_refused():
    with pytest.raises(ProductionConfigError):
        assert_safe_for_environment(Settings(_env_file=None, environment="prod"))


def test_allow_stub_false_disables_stub_mode_outside_production():
    cfg = Settings(_env_file=None, environment="local", allow_stub=False)
    assert cfg.stub_would_activate is True
    assert cfg.llm_stub_mode is False
    assert Settings(_env_file=None, environment="local").llm_stub_mode is True


def test_stub_defaults_off_in_production():
    assert Settings(_env_file=None, environment="production").stub_allowed is False


def test_llm_service_fails_loudly_instead_of_fabricating(monkeypatch):
    """With stubs disallowed and no key, extraction must not return synthetic data."""
    from app.core.config import settings
    from app.llm import service
    from app.llm.provider import LLMProviderError

    monkeypatch.setattr(settings, "allow_stub", False)
    monkeypatch.setattr(settings, "llm_provider", None)
    assert service.is_stub_mode() is False
    with pytest.raises(LLMProviderError):
        service.extract_document(b"%PDF-1.7", "application/pdf", "prescription")


def _run_app_subprocess(env_overrides: dict[str, str], code: str) -> subprocess.CompletedProcess:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("JWT_", "S3_", "LLM_", "CLAMAV", "ALLOW_", "CONSENT_"))}
    env.update(env_overrides)
    return subprocess.run(
        [sys.executable, "-c", code], cwd=BACKEND, env=env, capture_output=True, text=True, timeout=60
    )


def test_app_refuses_to_start_in_production_with_defaults():
    code = (
        "from fastapi.testclient import TestClient\n"
        "from app.main import app\n"
        "with TestClient(app):\n"
        "    pass\n"
    )
    proc = _run_app_subprocess({"ENVIRONMENT": "production"}, code)
    assert proc.returncode != 0
    assert "Refusing to start with ENVIRONMENT=production" in (proc.stderr + proc.stdout)


def test_docs_are_disabled_in_production():
    code = (
        "from fastapi.testclient import TestClient\n"
        "from app.main import app\n"
        "c = TestClient(app)\n"
        "print(c.get('/docs').status_code, c.get('/openapi.json').status_code, c.get('/redoc').status_code)\n"
    )
    proc = _run_app_subprocess({"ENVIRONMENT": "production"}, code)
    assert proc.stdout.strip().endswith("404 404 404"), proc.stderr


def test_docs_are_enabled_locally(client):
    assert client.get("/openapi.json").status_code == 200


def test_demo_seeding_refused_in_production():
    with pytest.raises(SystemExit) as info:
        refuse_demo_seeding(Settings(_env_file=None, environment="production"))
    assert "create-admin" in str(info.value)
    refuse_demo_seeding(Settings(_env_file=None, environment="local"))


@pytest.mark.parametrize("module", ["scripts.seed", "scripts.seed_demo", "scripts.seed_cohort"])
def test_seed_scripts_refuse_in_production(module):
    proc = _run_app_subprocess(
        {"ENVIRONMENT": "production", "DATABASE_URL": "postgresql+psycopg://x:y@127.0.0.1:1/none"},
        f"import {module} as m; m.seed()",
    )
    assert proc.returncode != 0
    assert "Refusing to seed demo data" in (proc.stderr + proc.stdout)


# ---------------------------------------------------------------------------
# Health probes
# ---------------------------------------------------------------------------
def test_health_live_and_legacy(client):
    assert client.get("/health/live").json() == {"status": "ok"}
    assert client.get("/health").json() == {"status": "ok"}


def test_health_ready_reports_unmigrated_database(client):
    from tests.conftest import is_postgres

    resp = client.get("/health/ready")
    body = resp.json()
    if is_postgres():
        assert resp.status_code == 200 and body["checks"] == {"database": "ok", "migrations": "ok"}
    else:
        # SQLite test DB is built with create_all, so there is no alembic_version.
        assert resp.status_code == 503
        assert body["checks"]["database"] == "ok"
        assert body["checks"]["migrations"] == "missing"


def test_health_ready_when_behind(client, engine):
    from sqlalchemy import text

    from tests.conftest import is_postgres

    if is_postgres():
        pytest.skip("would rewrite the shared test database's alembic_version")
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL)"))
        conn.execute(text("INSERT INTO alembic_version VALUES ('0003_governance')"))
    resp = client.get("/health/ready")
    assert resp.status_code == 503
    assert resp.json()["checks"]["migrations"] == "behind"


def test_health_ready_when_database_unreachable(client, monkeypatch):
    from app.db import session as db_session

    def broken():
        raise RuntimeError("no database")

    monkeypatch.setattr(db_session, "get_engine", broken)
    resp = client.get("/health/ready")
    assert resp.status_code == 503
    assert resp.json()["checks"]["database"] == "unreachable"
