"""Application configuration.

All configuration is env-driven (see .env.example). Sensible defaults are
provided for local development so the app can boot without a populated .env.
Never hardcode secrets or per-environment URLs anywhere else in the codebase.
"""

from __future__ import annotations

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict

#: The JWT secret shipped in the repo and .env.example. Never valid in production.
DEFAULT_JWT_SECRET = "dev-insecure-change-me-please-set-a-real-32b-secret"
#: Object-store credentials shipped as local defaults (MinIO). Never valid in production.
DEFAULT_S3_KEYS = frozenset({"minioadmin", "changeme", ""})
#: Recognised deployment environments.
ENVIRONMENTS = ("local", "development", "test", "staging", "production")


class Settings(BaseSettings):
    """Typed settings loaded from environment / .env file."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
        # "ALLOW_STUB=" in .env means "unset", not an invalid bool.
        env_ignore_empty=True,
    )

    # App -------------------------------------------------------------------
    app_name: str = "Doc-mate"
    environment: str = "local"
    # Comma-separated in env; parsed into a list by the property below.
    cors_origins: str = "http://localhost:3000"

    # Database --------------------------------------------------------------
    database_url: str = "postgresql+psycopg://docmate:docmate@localhost:5432/docmate"

    # Auth ------------------------------------------------------------------
    jwt_secret: str = DEFAULT_JWT_SECRET
    jwt_algorithm: str = "HS256"
    # Legacy (pre-hardening) lifetime knob. No longer used: access tokens are
    # short-lived (ACCESS_TOKEN_MINUTES) and renewed through refresh tokens.
    jwt_expiry: int = 1440  # minutes
    # Key id stamped in the JWT header for the current signing key.
    jwt_kid: str = "primary"
    # Retired keys still accepted for verification during a rotation window,
    # as "kid:secret,kid:secret". Never used to sign.
    jwt_previous_keys: str = ""
    access_token_minutes: int = 15
    refresh_token_days: int = 7
    # A session with no authenticated activity for this long is closed.
    session_idle_minutes: int = 15

    # Cookies (browser sessions) ---------------------------------------------
    cookie_domain: str | None = None
    # None -> secure in production/staging, plain http allowed elsewhere.
    cookie_secure: bool | None = None
    # Path of the refresh cookie. Behind a proxy that serves the API under a
    # prefix (Caddy strips /api), set this to "/api/auth" so the browser sends
    # the cookie to /api/auth/refresh.
    refresh_cookie_path: str = "/auth"

    # Passwords, lockout and MFA --------------------------------------------
    password_min_length: int = 15
    password_max_length: int = 128
    lockout_threshold: int = 5
    lockout_base_minutes: int = 1
    lockout_max_minutes: int = 60
    # Roles that must enrol TOTP before they can use the app.
    mfa_required_roles: str = "admin"
    # Fernet key(s) (comma-separated, newest first) encrypting TOTP secrets at
    # rest. Required in production; derived from JWT_SECRET elsewhere.
    mfa_encryption_key: str | None = None
    mfa_issuer: str = "Doc-mate"

    # Rate limiting -----------------------------------------------------------
    # "db" (shared across workers via Postgres) or "memory" (per process).
    rate_limit_backend: str = "db"
    # Per account (email). RATE_LIMIT_LOGIN_IP is per client address and is
    # higher because a whole OPD may sit behind one NAT address.
    rate_limit_login: str = "5/minute"
    rate_limit_login_ip: str = "60/minute"
    rate_limit_refresh: str = "30/minute"
    rate_limit_mfa: str = "5/minute"
    rate_limit_llm: str = "20/minute"
    rate_limit_lookup: str = "30/minute"
    # Per client IP on the public waiting-room display (GET /display/{token}).
    # A TV polling every 5 s uses 12/minute; several screens can share a NAT.
    rate_limit_display: str = "120/minute"

    # Uploads -------------------------------------------------------------------
    max_upload_mb: int = 25
    # Body cap for every non-upload request.
    max_request_mb: int = 2
    clamav_host: str | None = None
    clamav_port: int = 3310
    clamav_timeout_seconds: float = 30.0
    # "auto" (scan when CLAMAV_HOST is set) or "off" (explicitly no scan).
    upload_scan: str = "auto"

    # Logging ---------------------------------------------------------------------
    # None -> json in production/staging, console elsewhere.
    log_format: str | None = None
    log_level: str = "INFO"

    # Database roles (migrations) --------------------------------------------
    # Login role the API connects as; migration 0004 revokes UPDATE/DELETE on
    # the audit table from it. Leave unset when the app connects as the owner.
    db_app_role: str | None = None

    # Stub mode ---------------------------------------------------------------
    # None -> allowed everywhere except production. In production it must be
    # false (or unset) and the startup guard refuses to boot otherwise.
    allow_stub: bool | None = None

    # Governance ------------------------------------------------------------
    # How the consent gate on clinically sensitive reads behaves:
    #   "audit_only" (DEFAULT) — evaluate consent, audit the decision, never
    #                            block. Safe for the demo and the smoke test.
    #   "enforce"              — a denied decision returns 403 unless the
    #                            caller supplies a break-glass reason.
    #   "off"                  — skip the check entirely (no audit row).
    consent_enforcement: str = "audit_only"

    # Data-principal rights, retention, breach (docs/COMPLIANCE.md) ----------
    # Response window for access/correction/erasure/nomination requests. The
    # DPDP Rules set no number for these; grievances use the Rule 14(3)
    # outer limit of 90 days, which this value may not exceed.
    data_request_due_days: int = 30
    grievance_due_days: int = 90
    # Grievance officer / DPO contact printed on consent notices and exports.
    grievance_officer_name: str = "Grievance Officer"
    grievance_officer_email: str = ""
    grievance_officer_phone: str = ""
    # Version label of the consent notice text in app/governance/notice.py.
    consent_notice_version: str = "2026-12"
    # Medical-record retention, counted from the patient's last contact.
    # 3 years is the IMC Regulations 2002 reg. 1.3.1 minimum; states, NABH
    # and medico-legal cases often require longer (set it per hospital).
    retention_opd_years: int = 3
    retention_document_years: int = 3
    # Audit-trail retention. Never below 365 days (DPDP Rules 6 and 8(3);
    # also covers the CERT-In 180-day log rule).
    retention_audit_days: int = 1461
    # Application logs live in the log shipper, not in the database; this
    # is the value the deployment must configure there (minimum 180 days).
    retention_app_log_days: int = 180
    # Hard purge also deletes inactive, never-restricted patients past
    # retention. Off by default: destroying medical records is a decision
    # for the hospital's records committee, not a default.
    retention_purge_inactive: bool = False
    # Write purged audit rows to object storage (JSONL) before deleting them.
    audit_archive_before_purge: bool = True

    # Job queue and workers (app.workers.settings reads these) --------------
    # Jobs one worker process runs at once (minimum 1).
    worker_concurrency: int = 2
    # Comma-separated queues a worker consumes; empty means all of
    # ocr,llm,embed,maintenance. Unknown names are ignored.
    worker_queues: str = ""
    # "procrastinate" (Postgres queue + worker process) or "eager" (run jobs
    # in-process right after commit; tests and SQLite). Empty: eager on
    # SQLite, procrastinate otherwise.
    job_queue_mode: str = ""
    # Retries after the first attempt.
    job_max_retries: int = 3
    # Exponential backoff base in seconds: retry n waits base**n (minimum 1).
    job_backoff_base: int = 4
    # A document "processing" this long with no live job is re-queued.
    stuck_job_minutes: int = 15
    # Summaries pre-generated for the next N waiting patients (0 disables).
    summary_pregen_ahead: int = 3

    # Object storage (S3-compatible) ----------------------------------------
    s3_endpoint: str = "http://localhost:9000"
    s3_bucket: str = "docmate"
    s3_access_key: str = "minioadmin"
    s3_secret_key: str = "minioadmin"
    s3_region: str = "us-east-1"

    # LLM layer (consumed only by app/llm) ------------------------------------
    # "vertex_ai" is the production provider (Gemini on Vertex AI, in India).
    # "ollama" / "vllm" are self-hosted. Empty or "stub" means offline stubs.
    llm_provider: str | None = None
    llm_model_multimodal: str | None = None
    llm_model_reasoning: str | None = None
    # Model that grades summary lines against their sources (faithfulness).
    llm_model_judge: str | None = None
    embedding_model: str | None = None
    # Width of chunks.embedding. Migration 0007 sets the column to this value
    # and gemini-embedding-001 is asked for exactly this many dimensions.
    embedding_dim: int = 768
    llm_timeout_seconds: float = 60.0
    # Retries for transient provider errors (network, 429, 5xx), per call.
    llm_max_retries: int = 2
    # Base URL of a self-hosted OpenAI-compatible / Ollama server.
    llm_api_base: str | None = None

    # Data residency ------------------------------------------------------------
    # "india": every provider endpoint must be on the in-India allow-list
    # (app/llm/residency.py), checked at startup. "none" disables the check
    # (never allowed in production).
    data_residency: str = "india"
    # Hosts the owner attests are inside India (self-hosted model servers,
    # self-hosted Langfuse, a private Sarvam deployment). Comma-separated.
    residency_extra_hosts: str = ""

    # Vertex AI (Gemini) ----------------------------------------------------------
    vertex_project: str | None = None
    vertex_location: str = "asia-south1"
    # Path to the service-account JSON key. GOOGLE_APPLICATION_CREDENTIALS
    # is used when this is unset.
    vertex_credentials_file: str | None = None
    # True on a host with Google Application Default Credentials (GCE, GKE).
    vertex_use_adc: bool = False
    # "dedicated" sends X-Vertex-AI-LLM-Request-Type: dedicated so calls use
    # Provisioned Throughput only and never spill over to pay-as-you-go.
    vertex_request_type: str | None = None
    # How the owner gets in-region ML processing in asia-south1 for online
    # calls: "provisioned_throughput" (Single Zone PT bought for the models
    # in use) or "unconfirmed". See docs/LLM.md.
    vertex_ml_processing: str = "unconfirmed"

    # Sarvam (Indic OCR second engine, speech-to-text, translation) -------------
    # The key is read from SARVAM_API_KEY at call time and never logged.
    sarvam_base_url: str = "https://api.sarvam.ai"
    sarvam_vision_enabled: bool = False
    # When true a Sarvam Vision failure fails the document; when false the
    # items keep a single-engine reading (ocr.agreement = "single").
    sarvam_vision_required: bool = False
    sarvam_vision_model: str = "sarvam-vision-v1"
    sarvam_vision_language: str = "en-IN"
    sarvam_vision_poll_seconds: float = 2.0
    sarvam_vision_max_wait_seconds: float = 120.0
    sarvam_stt_model: str = "saaras:v4"
    sarvam_translate_model: str = "sarvam-translate:v1"
    sarvam_timeout_seconds: float = 30.0

    # Observability (Langfuse, self-hosted) ------------------------------------
    langfuse_host: str | None = None
    langfuse_public_key: str | None = None
    langfuse_secret_key: str | None = None
    # Prompts and completions contain patient data. They are sent to Langfuse
    # only when this is true; otherwise traces carry metadata only.
    langfuse_capture_content: bool = False

    # Summary safety ------------------------------------------------------------------
    # "auto": an LLM judge in real mode, the lexical check in stub mode.
    # "llm" | "lexical": force one. Lines that fail are dropped ("drop") or
    # kept and marked ungrounded ("flag").
    faithfulness_mode: str = "auto"
    faithfulness_action: str = "drop"

    @property
    def environment_name(self) -> str:
        return (self.environment or "local").strip().lower()

    @property
    def is_production(self) -> bool:
        return self.environment_name == "production"

    @property
    def is_hardened_env(self) -> bool:
        """Production-like environments (secure cookies, JSON logs)."""
        return self.environment_name in ("production", "staging")

    @property
    def stub_allowed(self) -> bool:
        """Whether the deterministic offline stubs may ever be used."""
        if self.allow_stub is None:
            return not self.is_production
        return bool(self.allow_stub)

    @property
    def cookies_secure(self) -> bool:
        if self.cookie_secure is None:
            return self.is_hardened_env
        return bool(self.cookie_secure)

    @property
    def log_format_name(self) -> str:
        fmt = (self.log_format or "").strip().lower()
        if fmt in ("json", "console"):
            return fmt
        return "json" if self.is_hardened_env else "console"

    @property
    def mfa_required_role_set(self) -> frozenset[str]:
        return frozenset(
            r.strip().lower() for r in self.mfa_required_roles.split(",") if r.strip()
        )

    @property
    def upload_scan_mode(self) -> str:
        """``clamav`` when a scanner is configured, ``off`` when explicitly
        disabled, ``unconfigured`` otherwise (refused in production)."""
        if (self.upload_scan or "").strip().lower() == "off":
            return "off"
        if self.clamav_host:
            return "clamav"
        return "unconfigured"

    @property
    def consent_mode(self) -> str:
        """Validated consent-enforcement mode; unknown values fail safe.

        An unrecognised value degrades to ``audit_only`` rather than ``off`` —
        a typo must never silently disable the governance trail.
        """
        mode = (self.consent_enforcement or "").strip().lower()
        return mode if mode in ("off", "audit_only", "enforce") else "audit_only"

    @property
    def cors_origins_list(self) -> list[str]:
        """CORS origins as a clean list."""
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def residency_india(self) -> bool:
        return (self.data_residency or "").strip().lower() != "none"

    @property
    def residency_extra_host_set(self) -> frozenset[str]:
        return frozenset(
            h.strip().lower() for h in (self.residency_extra_hosts or "").split(",") if h.strip()
        )

    @property
    def provider_name(self) -> str:
        return (self.llm_provider or "").strip().lower()

    def vertex_credentials_path(self) -> str | None:
        """Service-account key file for Vertex, if one is configured."""
        import os

        return self.vertex_credentials_file or os.environ.get("GOOGLE_APPLICATION_CREDENTIALS") or None

    def vertex_configured(self) -> bool:
        if not self.vertex_project:
            return False
        return bool(self.vertex_use_adc or self.vertex_credentials_path())

    def sarvam_api_key(self) -> str | None:
        """SARVAM_API_KEY from the environment. Never logged."""
        import os

        return os.environ.get("SARVAM_API_KEY") or None

    @property
    def sarvam_configured(self) -> bool:
        return self.sarvam_api_key() is not None

    @property
    def langfuse_enabled(self) -> bool:
        return bool(self.langfuse_public_key and self.langfuse_secret_key)

    def provider_api_key(self) -> str | None:
        """Look up the ``<PROVIDER>_API_KEY`` for the configured provider.

        Read from the process environment (the same place LiteLLM reads keys
        from). Returns ``None`` when unset so callers can fall back to stub
        mode. Never logs or returns the value anywhere but here.
        """
        import os

        provider = (self.llm_provider or "").strip().upper()
        if not provider:
            return None
        return os.environ.get(f"{provider}_API_KEY") or None

    @property
    def llm_stub_mode(self) -> bool:
        """True when the deterministic offline stubs should be used.

        Stub mode is active when no provider is configured, the provider is
        explicitly ``stub``, or the provider's API key is not present in the
        environment, **and** stubs are allowed (``ALLOW_STUB``; never in
        production). When stubs are not allowed this is always False: a
        missing key then makes provider calls fail loudly instead of quietly
        writing synthetic clinical data into real records.
        """
        if not self.stub_allowed:
            return False
        return self.stub_would_activate

    @property
    def stub_would_activate(self) -> bool:
        """True when the LLM configuration is incomplete (stub-shaped)."""
        provider = self.provider_name
        if provider in ("", "stub"):
            return True
        if provider == "vertex_ai":
            # Vertex authenticates with a service account, not an API key.
            return not self.vertex_configured()
        return self.provider_api_key() is None


class ProductionConfigError(RuntimeError):
    """Raised at startup when production settings are unsafe."""


def production_config_problems(cfg: "Settings") -> list[str]:
    """Every reason ``cfg`` is unsafe to run as ENVIRONMENT=production.

    Values are never echoed back (they may be secrets); only the variable name
    and what is wrong with it.
    """
    problems: list[str] = []
    secret = cfg.jwt_secret or ""
    if secret == DEFAULT_JWT_SECRET or len(secret.encode("utf-8")) < 32:
        problems.append("JWT_SECRET is the repository default or shorter than 32 bytes")
    for kid_secret in filter(None, (cfg.jwt_previous_keys or "").split(",")):
        _, _, old = kid_secret.partition(":")
        if old == DEFAULT_JWT_SECRET or len(old.encode("utf-8")) < 32:
            problems.append("JWT_PREVIOUS_KEYS contains a default or short key")
            break
    if cfg.jwt_algorithm.upper() not in ("HS256", "HS384", "HS512"):
        problems.append("JWT_ALGORITHM must be an HMAC algorithm (HS256/HS384/HS512)")
    if cfg.s3_access_key in DEFAULT_S3_KEYS or cfg.s3_secret_key in DEFAULT_S3_KEYS:
        problems.append("S3_ACCESS_KEY / S3_SECRET_KEY are local defaults")
    if cfg.allow_stub:
        problems.append("ALLOW_STUB=true is not permitted in production")
    if cfg.stub_would_activate:
        problems.append(
            "LLM_PROVIDER / <PROVIDER>_API_KEY are not configured, so stub mode "
            "would fabricate clinical data"
        )
    if (cfg.consent_enforcement or "").strip().lower() != "enforce":
        problems.append("CONSENT_ENFORCEMENT must be 'enforce'")
    if any(o == "*" for o in cfg.cors_origins_list):
        problems.append("CORS_ORIGINS must not contain '*'")
    if cfg.upload_scan_mode == "unconfigured":
        problems.append("CLAMAV_HOST is not set; set it or UPLOAD_SCAN=off explicitly")
    if not cfg.mfa_encryption_key:
        problems.append("MFA_ENCRYPTION_KEY is not set")
    if cfg.cookie_secure is False:
        problems.append("COOKIE_SECURE=false is not permitted in production")
    if (cfg.rate_limit_backend or "").strip().lower() not in ("db", "memory"):
        problems.append("RATE_LIMIT_BACKEND must be 'db' or 'memory'")
    if not cfg.residency_india:
        problems.append("DATA_RESIDENCY=none is not permitted in production; use 'india'")
    if (
        cfg.residency_india
        and cfg.provider_name == "vertex_ai"
        and (cfg.vertex_ml_processing or "").strip().lower() != "provisioned_throughput"
    ):
        problems.append(
            "VERTEX_ML_PROCESSING must be 'provisioned_throughput': in asia-south1 Google "
            "guarantees in-region ML processing for online calls only on Single Zone "
            "Provisioned Throughput (see docs/LLM.md)"
        )
    return problems


def assert_safe_for_environment(cfg: "Settings | None" = None) -> None:
    """Refuse to run when ENVIRONMENT=production and the config is unsafe.

    Called from the API lifespan (and available to workers and the CLI).
    Raises :class:`ProductionConfigError` listing every problem at once.
    """
    cfg = cfg or settings
    if cfg.environment_name not in ENVIRONMENTS:
        raise ProductionConfigError(
            f"ENVIRONMENT must be one of {', '.join(ENVIRONMENTS)}"
        )
    # The residency guard applies in every environment: real patient data can
    # be uploaded to a staging or local install too.
    from app.llm.residency import residency_problems

    residency = residency_problems(cfg)
    if not cfg.is_production:
        if residency:
            raise ProductionConfigError(
                "Refusing to start with DATA_RESIDENCY=india:\n  - " + "\n  - ".join(residency)
            )
        return
    problems = production_config_problems(cfg) + residency
    if problems:
        raise ProductionConfigError(
            "Refusing to start with ENVIRONMENT=production:\n  - "
            + "\n  - ".join(problems)
        )


@lru_cache
def get_settings() -> Settings:
    """Cached settings singleton."""
    return Settings()


settings = get_settings()


def refuse_demo_seeding(cfg: "Settings | None" = None) -> None:
    """Abort demo/synthetic seeding when ENVIRONMENT=production.

    Demo users have published passwords and the cohort is fabricated clinical
    data; neither may ever exist in a production database.
    """
    cfg = cfg or settings
    if cfg.is_production:
        raise SystemExit(
            "Refusing to seed demo data with ENVIRONMENT=production. "
            "Create real accounts with: python -m app.cli create-admin"
        )
