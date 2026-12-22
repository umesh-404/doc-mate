"""Consent + audit schemas (Contract v3).

None of these shapes carry patient content — only ids, enums, timestamps and
staff-authored labels (consent purpose, actor name).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.db.models import AuditAction, ConsentScope, ConsentStatus

PurposeCode = Literal[
    "opd_care", "record_digitisation", "continuity_of_care", "abdm_linking", "quality_review"
]


# ---------------------------------------------------------------------------
# Consent
# ---------------------------------------------------------------------------
class ConsentGrantRequest(BaseModel):
    scope: ConsentScope = ConsentScope.full_record
    # Purpose of processing shown to the patient, e.g. "outpatient consult".
    purpose: str | None = Field(default=None, max_length=255)
    expires_at: datetime | None = None
    # DPDP Rules rule 3: the notice shown, in which language, and the
    # itemised purposes agreed (app.governance.notice).
    notice_version: str | None = Field(default=None, max_length=32)
    notice_language: Literal["en", "hi", "ta", "te"] | None = None
    purposes: list[PurposeCode] | None = Field(default=None, max_length=5)
    consenting_party: Literal["self", "parent", "guardian", "nominee"] | None = None


class ConsentRevokeRequest(BaseModel):
    # Coded reason; anything unrecognised is stored as "other" (see
    # app.governance.audit.ACCESS_REASONS).
    reason: str | None = Field(default=None, max_length=64)
    # Where the patient withdrew: as easy as giving (DPDP Act s.6(4)).
    channel: Literal["desk", "doctor", "phone", "other"] | None = None


class ConsentRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    patient_id: uuid.UUID
    scope: ConsentScope
    status: ConsentStatus
    purpose: str | None = None
    granted_at: datetime | None = None
    revoked_at: datetime | None = None
    expires_at: datetime | None = None
    notice_version: str | None = None
    notice_language: str | None = None
    purposes: list[str] | None = None
    consenting_party: str | None = None
    withdrawal_channel: str | None = None


class ConsentDecisionRead(BaseModel):
    """Result of a consent check, for UI gating."""

    allowed: bool
    reason: str
    consent_id: uuid.UUID | None = None
    break_glass: bool = False


# ---------------------------------------------------------------------------
# Audit
# ---------------------------------------------------------------------------
class AuditEntry(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    at: datetime
    actor_user_id: uuid.UUID | None = None
    actor_name: str | None = None
    actor_role: str | None = None
    action: AuditAction
    resource_type: str | None = None
    resource_id: uuid.UUID | None = None
    break_glass: bool = False
    reason: str | None = None
    outcome: int | None = None


class AuditListResponse(BaseModel):
    entries: list[AuditEntry]
