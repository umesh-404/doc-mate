"""Patient schemas."""

from __future__ import annotations

import uuid
from datetime import date, datetime

from pydantic import BaseModel, ConfigDict, Field


class PatientBase(BaseModel):
    full_name: str
    age: int | None = None
    sex: str | None = None
    abha_id: str | None = None
    phone: str | None = None
    preferred_language: str = "en"
    # Optional richer demographics (kept for FHIR-aligned data when available).
    gender: str | None = None
    date_of_birth: date | None = None
    demographics: dict | None = None
    # Hospital UHID/MRN. Generated from the facility code when omitted.
    uhid: str | None = None


class PatientCreate(PatientBase):
    # A language tag, never free text: it is copied into the summary prompt
    # (app.llm.provider.generate_summary) and must fit the 16-character column.
    preferred_language: str = Field(
        default="en", max_length=16, pattern=r"^[a-z]{2,3}(-[A-Za-z0-9]{2,8})?$"
    )
    # Required only when the caller is assigned to more than one facility.
    facility_id: uuid.UUID | None = None


class PatientRead(PatientBase):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    facility_id: uuid.UUID | None = None
    created_at: datetime
    updated_at: datetime
