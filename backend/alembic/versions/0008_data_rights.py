"""data-principal rights, retention, consent notice, breach incidents

* ``data_requests`` + ``data_request_events``: DPDP Act ss.11-14 requests.
* ``incidents`` + ``incident_events``: CERT-In 6-hour clock and DPDP rule 7.
* ``audit_checkpoints``: anchors that keep the audit hash chain verifiable
  after retention purges old rows. Append-only; each insert is checked
  against the live audit rows it anchors.
* ``patients`` gains the erasure restriction (restricted_at,
  restriction_reason, retention_until, legal_hold).
* ``consents`` gains the notice shown (version, language), itemised purposes,
  who consented and the withdrawal channel.
* The ``audit_logs`` append-only trigger now lets exactly one thing through:
  a DELETE issued by the SECURITY DEFINER function ``audit_logs_purge_range``
  for rows that are covered by a checkpoint and older than 365 days. Every
  other UPDATE/DELETE/TRUNCATE is still refused. The function runs with the
  owner's rights; ``DB_APP_ROLE`` (if set) may only EXECUTE it.
* ``audit_action`` gains the values these features audit (they remain after
  a downgrade, as in 0004 and 0006).

Revision ID: 0008_data_rights
Revises: 0007_ai_layer
Create Date: 2026-12-22 22:00:00
"""
from __future__ import annotations

import os
import re
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0008_data_rights"
down_revision: Union[str, Sequence[str], None] = "0007_ai_layer"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

NEW_AUDIT_ACTIONS = (
    "data_request_create",
    "data_request_update",
    "view_data_request",
    "data_export",
    "data_erasure",
    "retention_purge",
    "audit_purge",
    "view_retention",
    "incident_create",
    "incident_update",
    "view_incident",
    "view_consent_notice",
)

#: Must match app.governance.retention.AUDIT_FLOOR_DAYS.
AUDIT_FLOOR_DAYS = 365

APPEND_ONLY_FN_V2 = f"""
CREATE OR REPLACE FUNCTION audit_logs_append_only() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE'
       AND current_setting('docmate.audit_purge', true) = 'on'
       AND OLD.seq IS NOT NULL
       AND OLD.created_at < now() - interval '{AUDIT_FLOOR_DAYS} days'
       AND EXISTS (
           SELECT 1 FROM audit_checkpoints c
           WHERE OLD.seq BETWEEN c.from_seq AND c.through_seq
       ) THEN
        RETURN OLD;
    END IF;
    RAISE EXCEPTION 'audit_logs is append-only (% rejected)', TG_OP
        USING ERRCODE = 'insufficient_privilege';
END;
$$;
"""

APPEND_ONLY_FN_V1 = """
CREATE OR REPLACE FUNCTION audit_logs_append_only() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'audit_logs is append-only (% rejected)', TG_OP
        USING ERRCODE = 'insufficient_privilege';
END;
$$;
"""

PURGE_FN = """
CREATE OR REPLACE FUNCTION audit_logs_purge_range(p_from bigint, p_through bigint)
RETURNS integer
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
DECLARE
    n integer;
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM audit_checkpoints WHERE from_seq = p_from AND through_seq = p_through
    ) THEN
        RAISE EXCEPTION 'no audit checkpoint for % - %', p_from, p_through
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    PERFORM set_config('docmate.audit_purge', 'on', true);
    DELETE FROM audit_logs WHERE seq BETWEEN p_from AND p_through;
    GET DIAGNOSTICS n = ROW_COUNT;
    PERFORM set_config('docmate.audit_purge', 'off', true);
    RETURN n;
END;
$$;
"""

CHECKPOINT_FN = """
CREATE OR REPLACE FUNCTION audit_checkpoints_guard() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NEW.from_seq > NEW.through_seq
           OR NOT EXISTS (SELECT 1 FROM audit_logs WHERE seq = NEW.from_seq AND prev_hash = NEW.anchor_before)
           OR NOT EXISTS (SELECT 1 FROM audit_logs WHERE seq = NEW.through_seq AND row_hash = NEW.anchor_after)
           OR (SELECT count(*) FROM audit_logs WHERE seq BETWEEN NEW.from_seq AND NEW.through_seq)
              <> NEW.row_count THEN
            RAISE EXCEPTION 'audit checkpoint does not match the audit rows'
                USING ERRCODE = 'check_violation';
        END IF;
        RETURN NEW;
    END IF;
    RAISE EXCEPTION 'audit_checkpoints is append-only (% rejected)', TG_OP
        USING ERRCODE = 'insufficient_privilege';
END;
$$;
"""

_ROLE_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,62}$")


def _ts() -> list[sa.Column]:
    return [
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
    ]


def upgrade() -> None:
    bind = op.get_bind()
    for value in NEW_AUDIT_ACTIONS:
        op.execute(f"ALTER TYPE audit_action ADD VALUE IF NOT EXISTS '{value}'")

    # patients / consents ------------------------------------------------------
    op.add_column("patients", sa.Column("restricted_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("patients", sa.Column("restriction_reason", sa.String(32), nullable=True))
    op.add_column("patients", sa.Column("retention_until", sa.Date(), nullable=True))
    op.add_column(
        "patients",
        sa.Column("legal_hold", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )
    op.add_column("consents", sa.Column("notice_version", sa.String(32), nullable=True))
    op.add_column("consents", sa.Column("notice_language", sa.String(8), nullable=True))
    op.add_column("consents", sa.Column("purposes", postgresql.JSONB(astext_type=sa.Text()), nullable=True))
    op.add_column("consents", sa.Column("consenting_party", sa.String(16), nullable=True))
    op.add_column("consents", sa.Column("withdrawal_channel", sa.String(16), nullable=True))

    # data requests -------------------------------------------------------------
    op.create_table(
        "data_requests",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("patient_id", sa.UUID(), sa.ForeignKey("patients.id", ondelete="SET NULL"), nullable=True),
        sa.Column("patient_ref", sa.UUID(), nullable=False),
        sa.Column("facility_id", sa.UUID(), sa.ForeignKey("facilities.id", ondelete="SET NULL"), nullable=True),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("requester_relationship", sa.String(16), nullable=False),
        sa.Column("requester_name", sa.String(255), nullable=True),
        sa.Column("requester_contact", sa.String(64), nullable=True),
        sa.Column("verification_method", sa.String(32), nullable=False),
        sa.Column("details", sa.Text(), nullable=True),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("due_basis", sa.String(32), nullable=False),
        sa.Column("logged_by_user_id", sa.UUID(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("handled_by_user_id", sa.UUID(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("resolution", sa.Text(), nullable=True),
        sa.Column("linked_item_ids", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        *_ts(),
        sa.CheckConstraint(
            "kind IN ('access','correction','erasure','grievance','nomination')", name="ck_data_requests_kind"
        ),
        sa.CheckConstraint(
            "status IN ('received','in_review','fulfilled','rejected')", name="ck_data_requests_status"
        ),
        sa.CheckConstraint(
            "verification_method IN ('photo_id_in_person','abha_otp','registered_phone_otp',"
            "'guardian_with_id','nominee_with_proof','other')",
            name="ck_data_requests_verification",
        ),
    )
    op.create_index("ix_data_requests_patient_id", "data_requests", ["patient_id"])
    op.create_index("ix_data_requests_facility_id", "data_requests", ["facility_id"])
    op.create_table(
        "data_request_events",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("request_id", sa.UUID(), sa.ForeignKey("data_requests.id", ondelete="CASCADE"), nullable=False),
        sa.Column("at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("actor_user_id", sa.UUID(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("actor_role", sa.String(32), nullable=True),
        sa.Column("event", sa.String(32), nullable=False),
        sa.Column("from_status", sa.String(16), nullable=True),
        sa.Column("to_status", sa.String(16), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
    )
    op.create_index("ix_data_request_events_request_id", "data_request_events", ["request_id"])

    # incidents -------------------------------------------------------------------
    op.create_table(
        "incidents",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("facility_id", sa.UUID(), sa.ForeignKey("facilities.id", ondelete="SET NULL"), nullable=True),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("category", sa.String(48), nullable=False),
        sa.Column("severity", sa.String(16), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("detected_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reported_by_user_id", sa.UUID(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("personal_data_breach", sa.Boolean(), nullable=False),
        sa.Column("affected_principals_estimate", sa.Integer(), nullable=True),
        sa.Column("data_categories", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("cert_in_due_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("cert_in_reported_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cert_in_reference", sa.String(64), nullable=True),
        sa.Column("board_intimated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("board_report_due_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("board_report_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("board_reference", sa.String(64), nullable=True),
        sa.Column("principals_notified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("principals_notified_count", sa.Integer(), nullable=True),
        sa.Column("principals_channel", sa.String(32), nullable=True),
        sa.Column("contained_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        *_ts(),
        sa.CheckConstraint("status IN ('open','contained','closed')", name="ck_incidents_status"),
        sa.CheckConstraint("severity IN ('low','medium','high','critical')", name="ck_incidents_severity"),
    )
    op.create_index("ix_incidents_facility_id", "incidents", ["facility_id"])
    op.create_table(
        "incident_events",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("incident_id", sa.UUID(), sa.ForeignKey("incidents.id", ondelete="CASCADE"), nullable=False),
        sa.Column("at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("actor_user_id", sa.UUID(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("event", sa.String(32), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
    )
    op.create_index("ix_incident_events_incident_id", "incident_events", ["incident_id"])

    # audit checkpoints -------------------------------------------------------------
    op.create_table(
        "audit_checkpoints",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("from_seq", sa.BigInteger(), nullable=False),
        sa.Column("through_seq", sa.BigInteger(), nullable=False, unique=True),
        sa.Column("anchor_before", sa.String(64), nullable=False),
        sa.Column("anchor_after", sa.String(64), nullable=False),
        sa.Column("row_count", sa.Integer(), nullable=False),
        sa.Column("digest", sa.String(64), nullable=False),
        sa.Column("oldest_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("newest_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("archive_key", sa.String(1024), nullable=True),
        sa.Column("prev_checkpoint_hash", sa.String(64), nullable=False),
        sa.Column("checkpoint_hash", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
    )

    op.execute(CHECKPOINT_FN)
    op.execute(
        "CREATE TRIGGER audit_checkpoints_guard_rows BEFORE INSERT OR UPDATE OR DELETE ON audit_checkpoints "
        "FOR EACH ROW EXECUTE FUNCTION audit_checkpoints_guard()"
    )
    op.execute(
        "CREATE TRIGGER audit_checkpoints_no_truncate BEFORE TRUNCATE ON audit_checkpoints "
        "FOR EACH STATEMENT EXECUTE FUNCTION audit_checkpoints_guard()"
    )
    op.execute("REVOKE UPDATE, DELETE, TRUNCATE ON audit_checkpoints FROM PUBLIC")
    op.execute(APPEND_ONLY_FN_V2)
    op.execute(PURGE_FN)
    op.execute("REVOKE ALL ON FUNCTION audit_logs_purge_range(bigint, bigint) FROM PUBLIC")

    app_role = (os.environ.get("DB_APP_ROLE") or "").strip()
    if app_role:
        if not _ROLE_RE.match(app_role):
            raise RuntimeError("DB_APP_ROLE must be a plain role name")
        exists = bind.execute(sa.text("SELECT 1 FROM pg_roles WHERE rolname = :r"), {"r": app_role}).first()
        if exists:
            op.execute(f'GRANT SELECT, INSERT ON audit_checkpoints TO "{app_role}"')
            op.execute(f'REVOKE UPDATE, DELETE, TRUNCATE ON audit_checkpoints FROM "{app_role}"')
            op.execute(f'GRANT EXECUTE ON FUNCTION audit_logs_purge_range(bigint, bigint) TO "{app_role}"')
            op.execute(
                "GRANT SELECT, INSERT, UPDATE, DELETE ON data_requests, data_request_events, "
                f'incidents, incident_events TO "{app_role}"'
            )


def downgrade() -> None:
    op.execute(APPEND_ONLY_FN_V1)
    op.execute("DROP FUNCTION IF EXISTS audit_logs_purge_range(bigint, bigint)")
    op.execute("DROP TRIGGER IF EXISTS audit_checkpoints_no_truncate ON audit_checkpoints")
    op.execute("DROP TRIGGER IF EXISTS audit_checkpoints_guard_rows ON audit_checkpoints")
    op.execute("DROP FUNCTION IF EXISTS audit_checkpoints_guard()")
    op.drop_table("audit_checkpoints")
    op.drop_index("ix_incident_events_incident_id", table_name="incident_events")
    op.drop_table("incident_events")
    op.drop_index("ix_incidents_facility_id", table_name="incidents")
    op.drop_table("incidents")
    op.drop_index("ix_data_request_events_request_id", table_name="data_request_events")
    op.drop_table("data_request_events")
    op.drop_index("ix_data_requests_facility_id", table_name="data_requests")
    op.drop_index("ix_data_requests_patient_id", table_name="data_requests")
    op.drop_table("data_requests")
    for column in ("withdrawal_channel", "consenting_party", "purposes", "notice_language", "notice_version"):
        op.drop_column("consents", column)
    for column in ("legal_hold", "retention_until", "restriction_reason", "restricted_at"):
        op.drop_column("patients", column)
