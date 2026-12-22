"""security hardening: auth sessions, lockout/MFA, admin role, append-only
hash-chained audit trail, rate-limit counters

Revision ID: 0004_security_hardening
Revises: 0003_governance
Create Date: 2026-12-22 10:00:00

* ``user_role`` gains ``admin``; ``audit_action`` gains the new audited actions.
* ``users`` gains lockout, password-change and TOTP columns.
* ``auth_sessions`` / ``refresh_tokens`` hold logins and rotating refresh
  tokens (hashed); ``rate_limit_hits`` holds shared rate-limit windows.
* ``audit_logs`` gains outcome / request context / coded details and the hash
  chain (``seq``, ``prev_hash``, ``row_hash``); existing rows are chained in
  ``created_at`` order. Its foreign keys to ``users`` and ``patients`` are
  dropped so deleting either can never rewrite history (ON DELETE SET NULL was
  an UPDATE of the audit trail).
* Append-only: a trigger rejects UPDATE and DELETE (row level) and TRUNCATE
  (statement level). UPDATE/DELETE/TRUNCATE are revoked from PUBLIC and, when
  ``DB_APP_ROLE`` names the login role the API uses, from that role (which is
  granted SELECT/INSERT). Run migrations as the table owner and the API as a
  separate non-owner role so the app cannot disable the trigger.

Downgrade note: Postgres cannot drop enum values, so the added ``user_role`` /
``audit_action`` values remain after a downgrade (harmless).
"""

from __future__ import annotations

import os
import re
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0004_security_hardening"
down_revision: Union[str, None] = "0003_governance"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

NEW_AUDIT_ACTIONS = (
    "create_patient",
    "list_patients",
    "list_documents",
    "upload_document",
    "view_consent",
    "view_audit",
    "view_consult_note",
    "capture_consult",
    "verify_consult",
    "view_clinical_data",
    "view_triage",
    "view_evaluation",
    "abha_lookup",
    "search_record",
    "transcribe_audio",
    "view_surveillance",
    "login_success",
    "login_failure",
    "logout",
    "refresh_reuse",
    "password_change",
    "mfa_enroll",
    "mfa_disable",
    "user_create",
    "user_deactivate",
    "user_reactivate",
    "user_password_reset",
    "user_unlock",
    "user_role_change",
    "user_mfa_reset",
    "list_users",
    "audit_verify",
)

APPEND_ONLY_FN = """
CREATE OR REPLACE FUNCTION audit_logs_append_only() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'audit_logs is append-only (% rejected)', TG_OP
        USING ERRCODE = 'insufficient_privilege';
END;
$$;
"""

_ROLE_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,62}$")


def _backfill_chain(bind) -> None:
    """Chain pre-existing audit rows in created_at order (algorithm v1)."""
    from app.governance.audit_chain import GENESIS_HASH, compute_row_hash

    rows = bind.execute(
        sa.text(
            "SELECT id, created_at, actor_user_id, actor_role, action::text AS action, "
            "resource_type, resource_id, patient_id, break_glass, reason "
            "FROM audit_logs ORDER BY created_at, id"
        )
    ).mappings().all()
    prev = GENESIS_HASH
    for seq, row in enumerate(rows, start=1):
        record = dict(row)
        record.update(
            seq=seq,
            outcome=None,
            request_id=None,
            client_ip=None,
            user_agent=None,
            details=None,
        )
        row_hash = compute_row_hash(prev, record)
        bind.execute(
            sa.text(
                "UPDATE audit_logs SET seq = :seq, prev_hash = :prev, row_hash = :hash "
                "WHERE id = :id"
            ),
            {"seq": seq, "prev": prev, "hash": row_hash, "id": row["id"]},
        )
        prev = row_hash


def upgrade() -> None:
    bind = op.get_bind()

    # Enum values (Postgres 12+: allowed in a transaction, not used here).
    op.execute("ALTER TYPE user_role ADD VALUE IF NOT EXISTS 'admin'")
    for value in NEW_AUDIT_ACTIONS:
        op.execute(f"ALTER TYPE audit_action ADD VALUE IF NOT EXISTS '{value}'")

    # users ------------------------------------------------------------------
    op.add_column("users", sa.Column("must_change_password", sa.Boolean(), server_default=sa.text("false"), nullable=False))
    op.add_column("users", sa.Column("password_changed_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("users", sa.Column("failed_login_count", sa.Integer(), server_default=sa.text("0"), nullable=False))
    op.add_column("users", sa.Column("locked_until", sa.DateTime(timezone=True), nullable=True))
    op.add_column("users", sa.Column("last_login_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("users", sa.Column("mfa_enabled", sa.Boolean(), server_default=sa.text("false"), nullable=False))
    op.add_column("users", sa.Column("mfa_secret_encrypted", sa.String(length=512), nullable=True))
    op.add_column("users", sa.Column("mfa_pending_secret_encrypted", sa.String(length=512), nullable=True))
    op.add_column("users", sa.Column("mfa_last_step", sa.BigInteger(), nullable=True))
    op.add_column("users", sa.Column("deactivated_at", sa.DateTime(timezone=True), nullable=True))
    # Case-insensitive uniqueness for logins.
    op.execute("CREATE UNIQUE INDEX IF NOT EXISTS ux_users_email_lower ON users (lower(email))")

    # auth sessions / refresh tokens / rate limits ----------------------------
    op.create_table(
        "auth_sessions",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("last_activity_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_reason", sa.String(length=32), nullable=True),
        sa.Column("mfa_verified", sa.Boolean(), nullable=False),
        sa.Column("client_ip", sa.String(length=45), nullable=True),
        sa.Column("user_agent", sa.String(length=256), nullable=True),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_auth_sessions_user_id", "auth_sessions", ["user_id"])
    op.create_table(
        "refresh_tokens",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("session_id", sa.UUID(), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("kid", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("replaced_by_id", sa.UUID(), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["session_id"], ["auth_sessions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_refresh_tokens_session_id", "refresh_tokens", ["session_id"])
    op.create_index("ix_refresh_tokens_token_hash", "refresh_tokens", ["token_hash"], unique=True)
    op.create_table(
        "rate_limit_hits",
        sa.Column("key", sa.String(length=200), nullable=False),
        sa.Column("count", sa.Integer(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("key"),
    )
    op.create_index("ix_rate_limit_hits_expires_at", "rate_limit_hits", ["expires_at"])

    # audit_logs ----------------------------------------------------------------
    op.drop_constraint("audit_logs_actor_user_id_fkey", "audit_logs", type_="foreignkey")
    op.drop_constraint("audit_logs_patient_id_fkey", "audit_logs", type_="foreignkey")
    op.add_column("audit_logs", sa.Column("seq", sa.BigInteger(), nullable=True))
    op.add_column("audit_logs", sa.Column("outcome", sa.Integer(), nullable=True))
    op.add_column("audit_logs", sa.Column("request_id", sa.String(length=64), nullable=True))
    op.add_column("audit_logs", sa.Column("client_ip", sa.String(length=45), nullable=True))
    op.add_column("audit_logs", sa.Column("user_agent", sa.String(length=256), nullable=True))
    op.add_column("audit_logs", sa.Column("details", postgresql.JSONB(astext_type=sa.Text()), nullable=True))
    op.add_column("audit_logs", sa.Column("prev_hash", sa.String(length=64), nullable=True))
    op.add_column("audit_logs", sa.Column("row_hash", sa.String(length=64), nullable=True))
    _backfill_chain(bind)
    op.create_index("ix_audit_logs_seq", "audit_logs", ["seq"], unique=True)

    # Append-only enforcement ----------------------------------------------------
    op.execute(APPEND_ONLY_FN)
    op.execute(
        "CREATE TRIGGER audit_logs_no_update_delete BEFORE UPDATE OR DELETE ON audit_logs "
        "FOR EACH ROW EXECUTE FUNCTION audit_logs_append_only()"
    )
    op.execute(
        "CREATE TRIGGER audit_logs_no_truncate BEFORE TRUNCATE ON audit_logs "
        "FOR EACH STATEMENT EXECUTE FUNCTION audit_logs_append_only()"
    )
    op.execute("REVOKE UPDATE, DELETE, TRUNCATE ON audit_logs FROM PUBLIC")
    app_role = (os.environ.get("DB_APP_ROLE") or "").strip()
    if app_role:
        if not _ROLE_RE.match(app_role):
            raise RuntimeError("DB_APP_ROLE must be a plain role name")
        exists = bind.execute(
            sa.text("SELECT 1 FROM pg_roles WHERE rolname = :r"), {"r": app_role}
        ).first()
        if exists:
            op.execute(f'GRANT SELECT, INSERT ON audit_logs TO "{app_role}"')
            op.execute(f'REVOKE UPDATE, DELETE, TRUNCATE ON audit_logs FROM "{app_role}"')
            op.execute(
                f'GRANT SELECT, INSERT, UPDATE, DELETE ON auth_sessions, refresh_tokens, '
                f'rate_limit_hits TO "{app_role}"'
            )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS audit_logs_no_truncate ON audit_logs")
    op.execute("DROP TRIGGER IF EXISTS audit_logs_no_update_delete ON audit_logs")
    op.execute("DROP FUNCTION IF EXISTS audit_logs_append_only()")
    op.drop_index("ix_audit_logs_seq", table_name="audit_logs")
    for column in ("row_hash", "prev_hash", "details", "user_agent", "client_ip", "request_id", "outcome", "seq"):
        op.drop_column("audit_logs", column)
    op.create_foreign_key(
        "audit_logs_actor_user_id_fkey", "audit_logs", "users", ["actor_user_id"], ["id"], ondelete="SET NULL"
    )
    op.create_foreign_key(
        "audit_logs_patient_id_fkey", "audit_logs", "patients", ["patient_id"], ["id"], ondelete="SET NULL"
    )
    op.drop_index("ix_rate_limit_hits_expires_at", table_name="rate_limit_hits")
    op.drop_table("rate_limit_hits")
    op.drop_index("ix_refresh_tokens_token_hash", table_name="refresh_tokens")
    op.drop_index("ix_refresh_tokens_session_id", table_name="refresh_tokens")
    op.drop_table("refresh_tokens")
    op.drop_index("ix_auth_sessions_user_id", table_name="auth_sessions")
    op.drop_table("auth_sessions")
    op.execute("DROP INDEX IF EXISTS ux_users_email_lower")
    for column in (
        "deactivated_at",
        "mfa_last_step",
        "mfa_pending_secret_encrypted",
        "mfa_secret_encrypted",
        "mfa_enabled",
        "last_login_at",
        "locked_until",
        "failed_login_count",
        "password_changed_at",
        "must_change_password",
    ):
        op.drop_column("users", column)
