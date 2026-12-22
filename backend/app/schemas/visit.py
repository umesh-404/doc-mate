"""Schemas for OPD visits, the department queue and the job/review endpoints."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

VisitStatusLiteral = Literal["waiting", "called", "in_consult", "done", "no_show", "cancelled"]
VisitSource = Literal["walk_in", "scan_share", "import", "appointment"]


class VisitCreate(BaseModel):
    patient_id: uuid.UUID
    department_id: uuid.UUID
    complaint: str | None = Field(default=None, max_length=2000)
    assigned_doctor_id: uuid.UUID | None = None
    source: VisitSource = "walk_in"
    external_ref: str | None = Field(default=None, max_length=128)


class VisitRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    patient_id: uuid.UUID
    facility_id: uuid.UUID
    department_id: uuid.UUID
    visit_date: date
    token_number: int
    token_label: str
    status: VisitStatusLiteral
    source: str
    external_ref: str | None = None
    complaint: str | None = None
    assigned_doctor_id: uuid.UUID | None = None
    encounter_id: uuid.UUID | None = None
    manual_priority: int | None = None
    priority_reason: str | None = None
    cancel_reason: str | None = None
    checked_in_at: datetime
    called_at: datetime | None = None
    consult_started_at: datetime | None = None
    completed_at: datetime | None = None
    no_show_at: datetime | None = None
    cancelled_at: datetime | None = None


class WorklistItem(VisitRead):
    """A worklist row: the visit plus the patient's display fields, so the
    doctor's screen needs no second lookup per row."""

    patient_name: str | None = None
    uhid: str | None = None
    age: int | None = None
    sex: str | None = None


class VisitTransition(BaseModel):
    status: VisitStatusLiteral
    reason: str | None = Field(default=None, max_length=255)


class VisitPriority(BaseModel):
    """Staff override of the suggested order. ``null`` clears it."""

    manual_priority: int | None = Field(default=None, ge=0, le=999)
    reason: str | None = Field(default=None, max_length=255)


class VisitAssign(BaseModel):
    doctor_id: uuid.UUID | None = None


class QueueItem(BaseModel):
    visit_id: uuid.UUID
    patient_id: uuid.UUID
    patient_name: str | None = None
    uhid: str | None = None
    age: int | None = None
    sex: str | None = None
    token_number: int
    token_label: str
    status: VisitStatusLiteral
    source: str
    complaint: str | None = None
    assigned_doctor_id: uuid.UUID | None = None
    encounter_id: uuid.UUID | None = None
    manual_priority: int | None = None
    priority_reason: str | None = None
    checked_in_at: datetime
    called_at: datetime | None = None
    consult_started_at: datetime | None = None
    completed_at: datetime | None = None
    # Suggested order (order=suggested only). A suggestion for staff, never a
    # decision; the numeric triage score is deliberately not included.
    suggested_rank: int | None = None
    suggested_level: Literal["emergency", "urgent", "routine"] | None = None
    suggestion_reason: str | None = None


class QueuePageRead(BaseModel):
    department_id: uuid.UUID
    date: date
    order: Literal["token", "suggested"]
    total: int
    limit: int
    offset: int
    items: list[QueueItem]
    disclaimer: str | None = None


class DisplayBoard(BaseModel):
    """Counter / TV display. Token labels only: no names, no scores."""

    department_id: uuid.UUID
    department_name: str
    date: date
    now_serving: list[str]
    up_next: list[str]
    waiting_count: int


class ImportRowError(BaseModel):
    row: int
    code: str
    message: str


class ImportResult(BaseModel):
    dry_run: bool
    created: int
    tokens: list[str] = []
    errors: list[ImportRowError] = []


class ProcessingStatus(BaseModel):
    document_id: uuid.UUID
    patient_id: uuid.UUID
    status: str
    attempts: int
    last_job_id: int | None = None
    error: str | None = None
    processing_started_at: datetime | None = None
    processed_at: datetime | None = None
    updated_at: datetime | None = None


class ProcessingList(BaseModel):
    total: int
    items: list[ProcessingStatus]


class ItemEdit(BaseModel):
    label: str | None = Field(default=None, min_length=1, max_length=512)
    value: str | None = Field(default=None, max_length=512)
    unit: str | None = Field(default=None, max_length=64)
    effective_date: date | None = None
    reason: str = Field(min_length=3, max_length=1000)


class ItemReject(BaseModel):
    reason: str = Field(min_length=3, max_length=1000)
