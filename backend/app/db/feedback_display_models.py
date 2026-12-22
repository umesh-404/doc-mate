"""Summary feedback, waiting-room display tokens and the derived-view cache
(migration 0006).

* :class:`SummaryFeedback` is one doctor's verdict on a part of a summary
  ("wrong", "missing", "unclear", "helpful"). It carries ids and codes plus an
  optional short note; aggregate views never join to patient names.
* :class:`DisplayToken` authorises one unattended waiting-room screen to read
  a department's token board. Only a SHA-256 of the token is stored.
* :class:`SummaryViewCache` holds translated / plain-language renderings of an
  (immutable) summary, keyed by summary id + language + mode, so every API
  worker shares one cache.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Integer, String, func
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin

FEEDBACK_KINDS = ("wrong", "missing", "unclear", "helpful")
VIEW_MODES = ("translated", "plain")


class SummaryFeedback(TimestampMixin, Base):
    __tablename__ = "summary_feedback"
    __table_args__ = (
        CheckConstraint(
            "kind IN ('wrong','missing','unclear','helpful')",
            name="ck_summary_feedback_kind",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    summary_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("summaries.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    patient_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("patients.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    # Copied from the patient when the feedback is given, for per-hospital views.
    facility_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("facilities.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    author_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    section_key: Mapped[str] = mapped_column(String(64), nullable=False)
    item_index: Mapped[int | None] = mapped_column(Integer, nullable=True)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    note: Mapped[str | None] = mapped_column(String(500), nullable=True)


class DisplayToken(TimestampMixin, Base):
    __tablename__ = "display_tokens"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    department_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("departments.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    # SHA-256 (hex) of the token; the token itself is shown once and never stored.
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    # Where the screen is, e.g. "Waiting hall TV". Not patient data.
    label: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class SummaryViewCache(Base):
    __tablename__ = "summary_view_cache"
    __table_args__ = (
        CheckConstraint("mode IN ('translated','plain')", name="ck_summary_view_cache_mode"),
    )

    summary_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("summaries.id", ondelete="CASCADE"),
        primary_key=True,
    )
    language: Mapped[str] = mapped_column(String(8), primary_key=True)
    mode: Mapped[str] = mapped_column(String(16), primary_key=True)
    # {"stub": bool, "value": <sections list | text>}
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
