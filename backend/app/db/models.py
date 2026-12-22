"""SQLAlchemy ORM models (FHIR-aligned, simplified).

See PROJECT.md sections 3 and 9. Entities map onto FHIR resources where noted.
UUID primary keys are used throughout so ids are opaque and non-enumerable.
"""

from __future__ import annotations

import enum
import uuid
from datetime import date, datetime

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy import Enum as SAEnum
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.config import settings
from app.db.base import Base, TimestampMixin


def _uuid_pk() -> Mapped[uuid.UUID]:
    return mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )


# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------
class UserRole(str, enum.Enum):
    reception = "reception"
    doctor = "doctor"
    # System administrator: user management and audit review. Not a clinical
    # role, so it has no access to patient content (docs/api/auth-admin.md).
    admin = "admin"


class DocumentStatus(str, enum.Enum):
    uploaded = "uploaded"
    processing = "processing"
    extracted = "extracted"
    verified = "verified"
    failed = "failed"


class DocumentType(str, enum.Enum):
    prescription = "prescription"
    lab_report = "lab_report"
    discharge_summary = "discharge_summary"
    scan_film = "scan_film"
    typed_note = "typed_note"
    other = "other"


class ClinicalItemKind(str, enum.Enum):
    observation = "observation"
    medication = "medication"
    allergy = "allergy"
    condition = "condition"
    procedure = "procedure"


# ---------------------------------------------------------------------------
# User (maps to no FHIR resource; app auth principal)
# ---------------------------------------------------------------------------
class User(TimestampMixin, Base):
    __tablename__ = "users"
    # Logins are case-insensitive, so uniqueness is too (migration 0004).
    __table_args__ = (
        Index("ux_users_email_lower", text("lower(email)"), unique=True),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    email: Mapped[str] = mapped_column(
        String(255), unique=True, index=True, nullable=False
    )
    full_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    hashed_password: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[UserRole] = mapped_column(
        SAEnum(UserRole, name="user_role"), nullable=False
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, default=True, nullable=False
    )

    # Security state (migration 0004) ------------------------------------
    must_change_password: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false", nullable=False
    )
    password_changed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    failed_login_count: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0", nullable=False
    )
    locked_until: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_login_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    mfa_enabled: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false", nullable=False
    )
    # Fernet-encrypted base32 TOTP secrets (never stored in clear).
    mfa_secret_encrypted: Mapped[str | None] = mapped_column(
        String(512), nullable=True
    )
    mfa_pending_secret_encrypted: Mapped[str | None] = mapped_column(
        String(512), nullable=True
    )
    # Last accepted TOTP time-step, so a code cannot be replayed.
    mfa_last_step: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    deactivated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


# ---------------------------------------------------------------------------
# Patient (FHIR: Patient)
# ---------------------------------------------------------------------------
class Patient(TimestampMixin, Base):
    __tablename__ = "patients"

    id: Mapped[uuid.UUID] = _uuid_pk()
    # ABHA-style 14-digit health id (synthetic in the demo).
    abha_id: Mapped[str | None] = mapped_column(
        String(32), unique=True, index=True, nullable=True
    )
    full_name: Mapped[str] = mapped_column(String(255), nullable=False)
    # ``sex`` and ``age`` mirror the API contract; ``gender``/``date_of_birth``
    # remain for richer FHIR-aligned demographics when available.
    sex: Mapped[str | None] = mapped_column(String(32), nullable=True)
    age: Mapped[int | None] = mapped_column(Integer, nullable=True)
    gender: Mapped[str | None] = mapped_column(String(32), nullable=True)
    date_of_birth: Mapped[date | None] = mapped_column(Date, nullable=True)
    phone: Mapped[str | None] = mapped_column(String(32), nullable=True)
    preferred_language: Mapped[str] = mapped_column(
        String(16), default="en", nullable=False
    )
    # Free-form additional demographics (address, emergency contact, etc.).
    demographics: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    # Hospital tenancy: the facility that registered the patient, and the
    # hospital's own UHID/MRN (unique per facility, see uq_patients_facility_uhid).
    facility_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("facilities.id", ondelete="RESTRICT"),
        index=True,
        nullable=True,
    )
    uhid: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # Data-principal erasure (migration 0008, app/governance/erasure.py). A
    # restricted record is kept only for mandatory medical-record retention:
    # it is hidden from every clinical view and hard-purged once
    # ``retention_until`` has passed, unless ``legal_hold`` is set.
    restricted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    restriction_reason: Mapped[str | None] = mapped_column(String(32), nullable=True)
    retention_until: Mapped[date | None] = mapped_column(Date, nullable=True)
    legal_hold: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false"), nullable=False
    )

    encounters: Mapped[list["Encounter"]] = relationship(
        back_populates="patient", cascade="all, delete-orphan"
    )
    documents: Mapped[list["Document"]] = relationship(
        back_populates="patient", cascade="all, delete-orphan"
    )


# ---------------------------------------------------------------------------
# Encounter (FHIR: Encounter)
# ---------------------------------------------------------------------------
class Encounter(TimestampMixin, Base):
    __tablename__ = "encounters"

    id: Mapped[uuid.UUID] = _uuid_pk()
    patient_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("patients.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(
        String(32), default="in_progress", nullable=False
    )
    occurred_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # OPD context: where and with whom the consultation happened.
    facility_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("facilities.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    department_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("departments.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    practitioner_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    ended_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    patient: Mapped["Patient"] = relationship(back_populates="encounters")
    documents: Mapped[list["Document"]] = relationship(
        back_populates="encounter"
    )
    summaries: Mapped[list["Summary"]] = relationship(
        back_populates="encounter", cascade="all, delete-orphan"
    )


# ---------------------------------------------------------------------------
# Document (FHIR: DocumentReference)
# ---------------------------------------------------------------------------
class Document(TimestampMixin, Base):
    __tablename__ = "documents"

    id: Mapped[uuid.UUID] = _uuid_pk()
    patient_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("patients.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    encounter_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("encounters.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    doc_type: Mapped[DocumentType] = mapped_column(
        SAEnum(DocumentType, name="document_type"),
        default=DocumentType.other,
        nullable=False,
    )
    status: Mapped[DocumentStatus] = mapped_column(
        SAEnum(DocumentStatus, name="document_status"),
        default=DocumentStatus.uploaded,
        nullable=False,
    )
    # Original filename and stored object-storage key (raw file reference).
    filename: Mapped[str | None] = mapped_column(String(512), nullable=True)
    content_type: Mapped[str | None] = mapped_column(String(255), nullable=True)
    storage_key: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    size_bytes: Mapped[int | None] = mapped_column(Integer, nullable=True)

    extracted_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    # Reason surfaced to the UI when status == failed.
    error_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Job-queue bookkeeping (app.workers): attempts made, the last queue job
    # id, and when processing started/finished. ``failed`` + attempts is the
    # dead-letter state the API exposes.
    processing_attempts: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0", nullable=False
    )
    last_job_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    processing_started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    processed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    patient: Mapped["Patient"] = relationship(back_populates="documents")
    encounter: Mapped["Encounter | None"] = relationship(
        back_populates="documents"
    )
    clinical_items: Mapped[list["ClinicalItem"]] = relationship(
        back_populates="source_document", cascade="all, delete-orphan"
    )
    chunks: Mapped[list["Chunk"]] = relationship(
        back_populates="document", cascade="all, delete-orphan"
    )


# ---------------------------------------------------------------------------
# ClinicalItem (FHIR: Observation | MedicationRequest | AllergyIntolerance |
# Condition | Procedure). Always references its source Document for citations.
# ---------------------------------------------------------------------------
class ClinicalItem(TimestampMixin, Base):
    __tablename__ = "clinical_items"

    id: Mapped[uuid.UUID] = _uuid_pk()
    patient_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("patients.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    source_document_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("documents.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    kind: Mapped[ClinicalItemKind] = mapped_column(
        SAEnum(ClinicalItemKind, name="clinical_item_kind"), nullable=False
    )
    # Human-readable label, e.g. "Amoxicillin 500mg" or "HbA1c".
    label: Mapped[str] = mapped_column(String(512), nullable=False)
    value: Mapped[str | None] = mapped_column(String(512), nullable=True)
    unit: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # Structured payload normalized toward a FHIR resource shape.
    data: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    effective_date: Mapped[date | None] = mapped_column(Date, nullable=True)

    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    verified: Mapped[bool] = mapped_column(
        Boolean, default=False, nullable=False
    )
    # Verification provenance. ``review_status`` is one of ReviewStatus;
    # ``verified`` stays the boolean the rest of the code reads and is True
    # exactly when review_status is verified or edited.
    review_status: Mapped[str] = mapped_column(
        String(16), default="pending", server_default="pending", nullable=False
    )
    verified_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    verified_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # Why an item was edited or rejected (staff-entered, shown in review).
    review_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    # The extracted values before a human edit, kept for provenance.
    original_values: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    # Natural key of the extraction within its document (hash of kind, label,
    # value, unit, date). Unique per document so re-ingestion is idempotent.
    extraction_key: Mapped[str | None] = mapped_column(String(64), nullable=True)

    source_document: Mapped["Document"] = relationship(
        back_populates="clinical_items"
    )


# ---------------------------------------------------------------------------
# Chunk (text + embedding for RAG). Carries citation metadata.
# ---------------------------------------------------------------------------
class Chunk(TimestampMixin, Base):
    __tablename__ = "chunks"
    __table_args__ = (
        # Approximate nearest-neighbour index for cosine distance (pgvector
        # >= 0.5.0; migration 0007). Ignored by SQLite.
        Index(
            "ix_chunks_embedding_hnsw",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    patient_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("patients.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    document_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("documents.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    text: Mapped[str] = mapped_column(Text, nullable=False)
    embedding: Mapped[list[float] | None] = mapped_column(
        Vector(settings.embedding_dim), nullable=True
    )
    doc_type: Mapped[DocumentType | None] = mapped_column(
        SAEnum(DocumentType, name="document_type"), nullable=True
    )
    doc_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    # Anchor used to open the exact source region for a citation (page, bbox…).
    citation_anchor: Mapped[dict | None] = mapped_column(JSONB, nullable=True)

    document: Mapped["Document"] = relationship(back_populates="chunks")


# ---------------------------------------------------------------------------
# Summary (generated patient snapshot for an encounter).
# ---------------------------------------------------------------------------
class Summary(TimestampMixin, Base):
    __tablename__ = "summaries"

    id: Mapped[uuid.UUID] = _uuid_pk()
    # Summaries are patient-scoped in the API contract; the encounter link is
    # optional so a snapshot can be generated without an open encounter.
    encounter_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("encounters.id", ondelete="CASCADE"),
        index=True,
        nullable=True,
    )
    patient_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("patients.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    language: Mapped[str] = mapped_column(
        String(16), default="en", nullable=False
    )
    # Structured sections with per-item citations (see PROJECT.md §6b).
    sections: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    # Generation metadata: model, provider, retrieval params, timings.
    generation_metadata: Mapped[dict | None] = mapped_column(
        JSONB, nullable=True
    )

    encounter: Mapped["Encounter"] = relationship(back_populates="summaries")


# ---------------------------------------------------------------------------
# Governance: consent + access audit (DPDP Act 2023 alignment)
# ---------------------------------------------------------------------------
class ConsentScope(str, enum.Enum):
    full_record = "full_record"
    summary_only = "summary_only"
    documents_only = "documents_only"


class ConsentStatus(str, enum.Enum):
    granted = "granted"
    revoked = "revoked"
    expired = "expired"


class AuditAction(str, enum.Enum):
    view_patient = "view_patient"
    view_summary = "view_summary"
    view_document = "view_document"
    generate_summary = "generate_summary"
    verify_items = "verify_items"
    export_fhir = "export_fhir"
    consent_grant = "consent_grant"
    consent_revoke = "consent_revoke"
    break_glass = "break_glass"
    # Added in migration 0004 (security hardening).
    create_patient = "create_patient"
    list_patients = "list_patients"
    list_documents = "list_documents"
    upload_document = "upload_document"
    view_consent = "view_consent"
    view_audit = "view_audit"
    view_consult_note = "view_consult_note"
    capture_consult = "capture_consult"
    verify_consult = "verify_consult"
    view_clinical_data = "view_clinical_data"
    view_triage = "view_triage"
    view_evaluation = "view_evaluation"
    abha_lookup = "abha_lookup"
    search_record = "search_record"
    transcribe_audio = "transcribe_audio"
    view_surveillance = "view_surveillance"
    login_success = "login_success"
    login_failure = "login_failure"
    logout = "logout"
    refresh_reuse = "refresh_reuse"
    password_change = "password_change"
    mfa_enroll = "mfa_enroll"
    mfa_disable = "mfa_disable"
    user_create = "user_create"
    user_deactivate = "user_deactivate"
    user_reactivate = "user_reactivate"
    user_password_reset = "user_password_reset"
    user_unlock = "user_unlock"
    user_role_change = "user_role_change"
    user_mfa_reset = "user_mfa_reset"
    list_users = "list_users"
    audit_verify = "audit_verify"
    # Added in migration 0006 (feedback + waiting-room display).
    summary_feedback = "summary_feedback"
    view_feedback = "view_feedback"
    display_token_create = "display_token_create"
    display_token_revoke = "display_token_revoke"
    list_display_tokens = "list_display_tokens"
    # Data-principal rights, retention and breach handling (0008)
    data_request_create = "data_request_create"
    data_request_update = "data_request_update"
    view_data_request = "view_data_request"
    data_export = "data_export"
    data_erasure = "data_erasure"
    retention_purge = "retention_purge"
    audit_purge = "audit_purge"
    view_retention = "view_retention"
    incident_create = "incident_create"
    incident_update = "incident_update"
    view_incident = "view_incident"
    view_consent_notice = "view_consent_notice"


class Consent(TimestampMixin, Base):
    """A patient's recorded consent for staff to access their record.

    Consent is explicit, scoped, and revocable in real time (DPDP Act 2023).
    """

    __tablename__ = "consents"

    id: Mapped[uuid.UUID] = _uuid_pk()
    patient_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("patients.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    scope: Mapped[ConsentScope] = mapped_column(
        SAEnum(ConsentScope, name="consent_scope"),
        default=ConsentScope.full_record,
        nullable=False,
    )
    status: Mapped[ConsentStatus] = mapped_column(
        SAEnum(ConsentStatus, name="consent_status"),
        default=ConsentStatus.granted,
        nullable=False,
    )
    # Why the record may be accessed, shown to the patient at collection time.
    purpose: Mapped[str | None] = mapped_column(String(255), nullable=True)
    granted_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    granted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    revoked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # Notice shown when consent was given (DPDP Rules, rule 3; migration 0008).
    notice_version: Mapped[str | None] = mapped_column(String(32), nullable=True)
    notice_language: Mapped[str | None] = mapped_column(String(8), nullable=True)
    # Itemised purpose codes from app.governance.notice.PURPOSES.
    purposes: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    # self | parent | guardian | nominee (children and persons with disability).
    consenting_party: Mapped[str | None] = mapped_column(String(16), nullable=True)
    # Where the withdrawal was taken (desk | doctor | phone | other).
    withdrawal_channel: Mapped[str | None] = mapped_column(String(16), nullable=True)


class AuditLog(TimestampMixin, Base):
    """Append-only, hash-chained record of who accessed what, and why.

    Never store patient content here: ids, actor, action, outcome and coded
    values only, so the audit trail itself can never leak PHI (PROJECT.md
    sections 4 and 10).

    Integrity (migration 0004): rows are chained by ``seq`` with
    ``row_hash = sha256(prev_hash || canonical(row))`` (see
    :mod:`app.governance.audit_chain`), a trigger rejects UPDATE/DELETE/TRUNCATE
    on Postgres, and the actor/patient columns carry no foreign keys so that
    deleting a user or patient can never rewrite history.
    """

    __tablename__ = "audit_logs"

    id: Mapped[uuid.UUID] = _uuid_pk()
    # Position in the hash chain (1-based, gapless, unique).
    seq: Mapped[int | None] = mapped_column(
        BigInteger, unique=True, index=True, nullable=True
    )
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), index=True, nullable=True
    )
    actor_role: Mapped[str | None] = mapped_column(String(32), nullable=True)
    action: Mapped[AuditAction] = mapped_column(
        SAEnum(AuditAction, name="audit_action"), nullable=False
    )
    resource_type: Mapped[str | None] = mapped_column(String(64), nullable=True)
    resource_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    patient_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), index=True, nullable=True
    )
    # Emergency override: access granted without consent, flagged for review.
    break_glass: Mapped[bool] = mapped_column(
        Boolean, default=False, nullable=False
    )
    reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # HTTP status the audited request ended with (200, 403, 404...).
    outcome: Mapped[int | None] = mapped_column(Integer, nullable=True)
    request_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    client_ip: Mapped[str | None] = mapped_column(String(45), nullable=True)
    user_agent: Mapped[str | None] = mapped_column(String(256), nullable=True)
    # Coded, allow-listed extras (e.g. old/new role). Never free text.
    details: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    prev_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    row_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)


# ---------------------------------------------------------------------------
# Ambient consultation notes + summary evaluation
# ---------------------------------------------------------------------------
class ConsultNoteStatus(str, enum.Enum):
    captured = "captured"
    transcribing = "transcribing"
    drafted = "drafted"
    verified = "verified"
    failed = "failed"


class ConsultNote(TimestampMixin, Base):
    """A consultation captured as audio/text and structured into a note.

    The draft is always doctor-reviewed before it becomes part of the record;
    it proposes, it never concludes (PROJECT.md section 4).
    """

    __tablename__ = "consult_notes"

    id: Mapped[uuid.UUID] = _uuid_pk()
    patient_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("patients.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    encounter_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("encounters.id", ondelete="SET NULL"),
        nullable=True,
    )
    author_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    status: Mapped[ConsultNoteStatus] = mapped_column(
        SAEnum(ConsultNoteStatus, name="consult_note_status"),
        default=ConsultNoteStatus.captured,
        nullable=False,
    )
    language: Mapped[str] = mapped_column(
        String(16), default="en", nullable=False
    )
    # Object-storage key for the captured audio, if any.
    audio_key: Mapped[str | None] = mapped_column(String(512), nullable=True)
    transcript: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Structured note (subjective/objective/assessment-free plan) + citations.
    sections: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    error_reason: Mapped[str | None] = mapped_column(String(512), nullable=True)


class SummaryEval(TimestampMixin, Base):
    """Quality scores for a generated summary (faithfulness/completeness/…)."""

    __tablename__ = "summary_evals"

    id: Mapped[uuid.UUID] = _uuid_pk()
    summary_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("summaries.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    faithfulness: Mapped[float | None] = mapped_column(Float, nullable=True)
    completeness: Mapped[float | None] = mapped_column(Float, nullable=True)
    conciseness: Mapped[float | None] = mapped_column(Float, nullable=True)
    overall: Mapped[float | None] = mapped_column(Float, nullable=True)
    # How the scores were produced, e.g. "deterministic v1" or a judge model.
    method: Mapped[str | None] = mapped_column(String(64), nullable=True)
    details: Mapped[dict | None] = mapped_column(JSONB, nullable=True)


# ---------------------------------------------------------------------------
# Hospital model: facility, department, staff assignment (FHIR: Organization,
# HealthcareService/Location, PractitionerRole). Owned by the platform layer.
# ---------------------------------------------------------------------------
class ReviewStatus(str, enum.Enum):
    """Human review state of an extracted ClinicalItem."""

    pending = "pending"
    verified = "verified"
    edited = "edited"
    rejected = "rejected"


class StaffRoleContext(str, enum.Enum):
    """The role a user plays at a facility/department (PractitionerRole)."""

    reception = "reception"
    doctor = "doctor"
    nurse = "nurse"
    records = "records"
    admin = "admin"


class Facility(TimestampMixin, Base):
    """A hospital or health facility (tenant boundary for patient access)."""

    __tablename__ = "facilities"

    id: Mapped[uuid.UUID] = _uuid_pk()
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    # Short code used in generated UHIDs and token labels, e.g. "GGH".
    code: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    # ABDM Health Facility Registry id, when the facility is registered.
    hfr_id: Mapped[str | None] = mapped_column(
        String(64), unique=True, nullable=True
    )
    state: Mapped[str | None] = mapped_column(String(64), nullable=True)
    district: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # IANA zone used to decide what "today" means for the OPD queue.
    timezone: Mapped[str] = mapped_column(
        String(64), default="Asia/Kolkata", server_default="Asia/Kolkata",
        nullable=False,
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default="true", nullable=False
    )


class Department(TimestampMixin, Base):
    """An OPD department / service within a facility (e.g. General Medicine)."""

    __tablename__ = "departments"
    __table_args__ = (
        UniqueConstraint("facility_id", "code", name="uq_departments_facility_code"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    facility_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("facilities.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    code: Mapped[str] = mapped_column(String(32), nullable=False)
    # Prefix printed on token slips, e.g. "MED" -> "MED-012".
    token_prefix: Mapped[str | None] = mapped_column(String(16), nullable=True)
    is_active: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default="true", nullable=False
    )


class StaffAssignment(TimestampMixin, Base):
    """Links a user to a facility (and optionally a department) in a role.

    Patient access is scoped by these rows (app.core.scoping): a user sees only
    patients of facilities they hold an active assignment at.
    """

    __tablename__ = "staff_assignments"
    __table_args__ = (
        UniqueConstraint(
            "user_id",
            "facility_id",
            "department_id",
            "role_context",
            name="uq_staff_assignments_user_scope_role",
        ),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    facility_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("facilities.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    department_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("departments.id", ondelete="CASCADE"),
        index=True,
        nullable=True,
    )
    role_context: Mapped[str] = mapped_column(String(32), nullable=False)
    is_active: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default="true", nullable=False
    )


# Hospital UHID/MRN is unique within a facility (NULLs are allowed and distinct).
Index(
    "uq_patients_facility_uhid",
    Patient.facility_id,
    Patient.uhid,
    unique=True,
)


# ---------------------------------------------------------------------------
# OPD visit + token queue (FHIR: Appointment/EpisodeOfCare-lite). One row per
# patient registration for a department on a day.
# ---------------------------------------------------------------------------
class VisitStatus(str, enum.Enum):
    waiting = "waiting"
    called = "called"
    in_consult = "in_consult"
    done = "done"
    no_show = "no_show"
    cancelled = "cancelled"


VISIT_STATUS_VALUES = tuple(s.value for s in VisitStatus)


class Visit(TimestampMixin, Base):
    __tablename__ = "visits"
    __table_args__ = (
        UniqueConstraint(
            "department_id",
            "visit_date",
            "token_number",
            name="uq_visits_department_day_token",
        ),
        CheckConstraint(
            "status IN ('waiting','called','in_consult','done','no_show','cancelled')",
            name="ck_visits_status",
        ),
        Index("ix_visits_department_day_status", "department_id", "visit_date", "status"),
        # At most one live visit per patient per department per day.
        Index(
            "uq_visits_patient_department_day_active",
            "patient_id",
            "department_id",
            "visit_date",
            unique=True,
            postgresql_where=text("status IN ('waiting','called','in_consult')"),
            sqlite_where=text("status IN ('waiting','called','in_consult')"),
        ),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    patient_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("patients.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    facility_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("facilities.id", ondelete="RESTRICT"),
        index=True,
        nullable=False,
    )
    department_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("departments.id", ondelete="RESTRICT"),
        nullable=False,
    )
    visit_date: Mapped[date] = mapped_column(Date, nullable=False)
    token_number: Mapped[int] = mapped_column(Integer, nullable=False)
    token_label: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(
        String(16), default="waiting", server_default="waiting", nullable=False
    )
    # walk_in | scan_share | import | appointment
    source: Mapped[str] = mapped_column(
        String(16), default="walk_in", server_default="walk_in", nullable=False
    )
    # External token reference (e.g. ABDM Scan and Share token id).
    external_ref: Mapped[str | None] = mapped_column(String(128), nullable=True)
    complaint: Mapped[str | None] = mapped_column(Text, nullable=True)
    assigned_doctor_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    encounter_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("encounters.id", ondelete="SET NULL"),
        nullable=True,
    )
    # Staff override of the suggested order: lower sorts first. Never derived
    # from the triage score and never shown to patients.
    manual_priority: Mapped[int | None] = mapped_column(Integer, nullable=True)
    priority_reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    cancel_reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    # One timestamp per state change.
    checked_in_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    called_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    consult_started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    no_show_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    cancelled_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    patient: Mapped["Patient"] = relationship()
    department: Mapped["Department"] = relationship()


class TokenCounter(Base):
    """Per-department, per-day token sequence. Allocated with an atomic upsert
    (INSERT .. ON CONFLICT DO UPDATE .. RETURNING), so two receptionists can
    never receive the same token number."""

    __tablename__ = "token_counters"

    department_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("departments.id", ondelete="CASCADE"),
        primary_key=True,
    )
    counter_date: Mapped[date] = mapped_column(Date, primary_key=True)
    last_value: Mapped[int] = mapped_column(Integer, nullable=False)


class FacilityCounter(Base):
    """Named per-facility sequences (currently ``uhid``), same upsert scheme."""

    __tablename__ = "facility_counters"

    facility_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("facilities.id", ondelete="CASCADE"),
        primary_key=True,
    )
    name: Mapped[str] = mapped_column(String(32), primary_key=True)
    last_value: Mapped[int] = mapped_column(Integer, nullable=False)


# Re-ingestion idempotency backstop: one row per natural key per document.
Index(
    "uq_clinical_items_document_extraction_key",
    ClinicalItem.source_document_id,
    ClinicalItem.extraction_key,
    unique=True,
)
