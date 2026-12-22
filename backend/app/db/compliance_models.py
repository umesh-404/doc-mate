"""Data-principal requests, breach incidents and audit checkpoints (0008).

See docs/COMPLIANCE.md for the obligations each table serves.

* ``data_requests`` / ``data_request_events``: requests under sections 11-14
  of the DPDP Act 2023 (access, correction, erasure, grievance, nomination),
  logged at the desk and processed by the grievance officer, with an
  append-only event trail of every status change.
* ``incidents`` / ``incident_events``: security incidents and personal-data
  breaches, with the CERT-In 6-hour clock and the DPDP Rule 7 notifications.
* ``audit_checkpoints``: the anchors that keep the audit hash chain
  verifiable after retention purges a range of old rows.
"""

from __future__ import annotations

import enum
import uuid
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin


def _uuid_pk() -> Mapped[uuid.UUID]:
    return mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)


class DataRequestKind(str, enum.Enum):
    access = "access"  # DPDP Act s.11
    correction = "correction"  # s.12 (correction, completion, updating)
    erasure = "erasure"  # s.12(3)
    grievance = "grievance"  # s.13
    nomination = "nomination"  # s.14


class DataRequestStatus(str, enum.Enum):
    received = "received"
    in_review = "in_review"
    fulfilled = "fulfilled"
    rejected = "rejected"


class VerificationMethod(str, enum.Enum):
    """How the desk confirmed the requester is the data principal (or acts
    for them). Only the method is stored, never an ID number."""

    photo_id_in_person = "photo_id_in_person"
    abha_otp = "abha_otp"
    registered_phone_otp = "registered_phone_otp"
    guardian_with_id = "guardian_with_id"
    nominee_with_proof = "nominee_with_proof"
    other = "other"


KINDS = tuple(k.value for k in DataRequestKind)
STATUSES = tuple(s.value for s in DataRequestStatus)
METHODS = tuple(m.value for m in VerificationMethod)


def _in(values: tuple[str, ...]) -> str:
    return ",".join(f"'{v}'" for v in values)


class DataRequest(TimestampMixin, Base):
    __tablename__ = "data_requests"
    __table_args__ = (
        CheckConstraint(f"kind IN ({_in(KINDS)})", name="ck_data_requests_kind"),
        CheckConstraint(f"status IN ({_in(STATUSES)})", name="ck_data_requests_status"),
        CheckConstraint(
            f"verification_method IN ({_in(METHODS)})", name="ck_data_requests_verification"
        ),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    # SET NULL: the request outlives a hard purge of the patient, as the
    # hospital's evidence that the erasure was carried out.
    patient_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("patients.id", ondelete="SET NULL"), index=True, nullable=True
    )
    # Opaque copy of the patient id that survives the purge (no FK).
    patient_ref: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    facility_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("facilities.id", ondelete="SET NULL"), index=True, nullable=True
    )
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="received", nullable=False)
    # Who asked: the principal, a parent/guardian or a nominee (s.14).
    requester_relationship: Mapped[str] = mapped_column(String(16), default="self", nullable=False)
    requester_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    requester_contact: Mapped[str | None] = mapped_column(String(64), nullable=True)
    verification_method: Mapped[str] = mapped_column(String(32), nullable=False)
    # What the principal asked for, in the desk's words (patient-supplied).
    details: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Correction: [{item_id, field, requested_value}]; nomination: nominee.
    payload: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    due_basis: Mapped[str] = mapped_column(String(32), nullable=False)
    logged_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    handled_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Reason given to the principal when rejected (required then), or the
    # resolution note when fulfilled.
    resolution: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Clinical items corrected through PATCH /clinical-items/{id}.
    linked_item_ids: Mapped[list | None] = mapped_column(JSONB, nullable=True)


class DataRequestEvent(Base):
    """Append-only trail of a request: created, status changes, notes."""

    __tablename__ = "data_request_events"

    id: Mapped[uuid.UUID] = _uuid_pk()
    request_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("data_requests.id", ondelete="CASCADE"), index=True, nullable=False
    )
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    actor_role: Mapped[str | None] = mapped_column(String(32), nullable=True)
    event: Mapped[str] = mapped_column(String(32), nullable=False)
    from_status: Mapped[str | None] = mapped_column(String(16), nullable=True)
    to_status: Mapped[str | None] = mapped_column(String(16), nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)


class IncidentStatus(str, enum.Enum):
    open = "open"
    contained = "contained"
    closed = "closed"


INCIDENT_STATUSES = tuple(s.value for s in IncidentStatus)
SEVERITIES = ("low", "medium", "high", "critical")


class Incident(TimestampMixin, Base):
    __tablename__ = "incidents"
    __table_args__ = (
        CheckConstraint(f"status IN ({_in(INCIDENT_STATUSES)})", name="ck_incidents_status"),
        CheckConstraint(f"severity IN ({_in(SEVERITIES)})", name="ck_incidents_severity"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    facility_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("facilities.id", ondelete="SET NULL"), index=True, nullable=True
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    # CERT-In Directions 2022, Annexure I category, e.g. "unauthorised_access".
    category: Mapped[str] = mapped_column(String(48), nullable=False)
    severity: Mapped[str] = mapped_column(String(16), default="medium", nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="open", nullable=False)
    # When the hospital noticed it, or was told of it: starts both clocks.
    detected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    occurred_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reported_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    personal_data_breach: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    affected_principals_estimate: Mapped[int | None] = mapped_column(Integer, nullable=True)
    data_categories: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    # CERT-In: report within 6 hours of noticing.
    cert_in_due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    cert_in_reported_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cert_in_reference: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # DPDP Rule 7: intimation to the Board without delay, then the detailed
    # report within 72 hours of becoming aware.
    board_intimated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    board_report_due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    board_report_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    board_reference: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # DPDP Rule 7(1): each affected principal, without delay.
    principals_notified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    principals_notified_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    principals_channel: Mapped[str | None] = mapped_column(String(32), nullable=True)
    contained_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class IncidentEvent(Base):
    __tablename__ = "incident_events"

    id: Mapped[uuid.UUID] = _uuid_pk()
    incident_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("incidents.id", ondelete="CASCADE"), index=True, nullable=False
    )
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    event: Mapped[str] = mapped_column(String(32), nullable=False)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)


class AuditCheckpoint(Base):
    """Anchor for a purged range of ``audit_logs`` (seq from..through).

    ``anchor_before`` is the ``prev_hash`` the first purged row carried and
    ``anchor_after`` the ``row_hash`` of the last one, so the verifier can
    bridge the gap. ``digest`` is sha256 over the purged rows' hashes in
    order (matches the archived JSONL). Checkpoints are themselves chained
    (``prev_checkpoint_hash`` -> ``checkpoint_hash``) and, on Postgres,
    append-only and validated against the live rows on insert.
    """

    __tablename__ = "audit_checkpoints"

    id: Mapped[uuid.UUID] = _uuid_pk()
    from_seq: Mapped[int] = mapped_column(BigInteger, nullable=False)
    through_seq: Mapped[int] = mapped_column(BigInteger, unique=True, nullable=False)
    anchor_before: Mapped[str] = mapped_column(String(64), nullable=False)
    anchor_after: Mapped[str] = mapped_column(String(64), nullable=False)
    row_count: Mapped[int] = mapped_column(Integer, nullable=False)
    digest: Mapped[str] = mapped_column(String(64), nullable=False)
    oldest_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    newest_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    archive_key: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    prev_checkpoint_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    checkpoint_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


__all__ = [
    "AuditCheckpoint",
    "DataRequest",
    "DataRequestEvent",
    "DataRequestKind",
    "DataRequestStatus",
    "Incident",
    "IncidentEvent",
    "IncidentStatus",
    "VerificationMethod",
]
