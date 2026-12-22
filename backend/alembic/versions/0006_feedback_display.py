"""summary feedback, waiting-room display tokens, shared derived-view cache

* ``summary_feedback``: a doctor's wrong/missing/unclear/helpful verdict on a
  summary section or item.
* ``display_tokens``: revocable, expiring tokens for unattended waiting-room
  screens (only a SHA-256 of each token is stored).
* ``summary_view_cache``: translated / plain-language renderings of a summary,
  keyed by (summary_id, language, mode), shared by every API worker.
* ``audit_action`` gains the values these routes audit. Postgres cannot drop
  enum values, so they remain after a downgrade (harmless, as in 0004).

Revision ID: 0006_feedback_display
Revises: 0005_hospital_visits_queue
Create Date: 2026-12-22 20:00:00
"""
from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0006_feedback_display"
down_revision: Union[str, Sequence[str], None] = "0005_hospital_visits_queue"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

NEW_AUDIT_ACTIONS = (
    "summary_feedback",
    "view_feedback",
    "display_token_create",
    "display_token_revoke",
    "list_display_tokens",
)


def _ts() -> list[sa.Column]:
    return [
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
    ]


def upgrade() -> None:
    # New values are not used inside this migration (Postgres 12+ allows the
    # ALTER in a transaction as long as the value is not used before commit).
    for value in NEW_AUDIT_ACTIONS:
        op.execute(f"ALTER TYPE audit_action ADD VALUE IF NOT EXISTS '{value}'")

    op.create_table(
        "summary_feedback",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("summary_id", sa.UUID(), sa.ForeignKey("summaries.id", ondelete="CASCADE"), nullable=False),
        sa.Column("patient_id", sa.UUID(), sa.ForeignKey("patients.id", ondelete="CASCADE"), nullable=False),
        sa.Column("facility_id", sa.UUID(), sa.ForeignKey("facilities.id", ondelete="SET NULL"), nullable=True),
        sa.Column("author_user_id", sa.UUID(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("section_key", sa.String(64), nullable=False),
        sa.Column("item_index", sa.Integer(), nullable=True),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("note", sa.String(500), nullable=True),
        *_ts(),
        sa.CheckConstraint(
            "kind IN ('wrong','missing','unclear','helpful')", name="ck_summary_feedback_kind"
        ),
    )
    op.create_index("ix_summary_feedback_summary_id", "summary_feedback", ["summary_id"])
    op.create_index("ix_summary_feedback_patient_id", "summary_feedback", ["patient_id"])
    op.create_index("ix_summary_feedback_facility_id", "summary_feedback", ["facility_id"])

    op.create_table(
        "display_tokens",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("department_id", sa.UUID(), sa.ForeignKey("departments.id", ondelete="CASCADE"), nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("label", sa.String(64), nullable=True),
        sa.Column("created_by_user_id", sa.UUID(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        *_ts(),
    )
    op.create_index("ix_display_tokens_department_id", "display_tokens", ["department_id"])

    op.create_table(
        "summary_view_cache",
        sa.Column("summary_id", sa.UUID(), sa.ForeignKey("summaries.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("language", sa.String(8), primary_key=True),
        sa.Column("mode", sa.String(16), primary_key=True),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("mode IN ('translated','plain')", name="ck_summary_view_cache_mode"),
    )


def downgrade() -> None:
    op.drop_table("summary_view_cache")
    op.drop_index("ix_display_tokens_department_id", table_name="display_tokens")
    op.drop_table("display_tokens")
    op.drop_index("ix_summary_feedback_facility_id", table_name="summary_feedback")
    op.drop_index("ix_summary_feedback_patient_id", table_name="summary_feedback")
    op.drop_index("ix_summary_feedback_summary_id", table_name="summary_feedback")
    op.drop_table("summary_feedback")
