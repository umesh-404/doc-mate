"""Schemas for data-principal requests, incidents, retention and the notice."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Kind = Literal["access", "correction", "erasure", "grievance", "nomination"]
Status = Literal["received", "in_review", "fulfilled", "rejected"]
Method = Literal[
    "photo_id_in_person",
    "abha_otp",
    "registered_phone_otp",
    "guardian_with_id",
    "nominee_with_proof",
    "other",
]
Relationship = Literal["self", "parent", "guardian", "nominee", "other"]


class Nominee(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    relationship: str = Field(min_length=1, max_length=40)
    contact: str | None = Field(default=None, max_length=40)


class CorrectionAsk(BaseModel):
    item_id: uuid.UUID | None = None
    field: Literal["label", "value", "unit", "effective_date", "demographics", "other"] = "other"
    requested_value: str | None = Field(default=None, max_length=255)


class DataRequestCreate(BaseModel):
    kind: Kind
    verification_method: Method
    requester_relationship: Relationship = "self"
    requester_name: str | None = Field(default=None, max_length=120)
    requester_contact: str | None = Field(default=None, max_length=40)
    details: str | None = Field(default=None, max_length=2000)
    received_at: datetime | None = None
    nominee: Nominee | None = None
    corrections: list[CorrectionAsk] | None = Field(default=None, max_length=20)

    @model_validator(mode="after")
    def _kind_fields(self) -> DataRequestCreate:
        if self.kind == "nomination" and self.nominee is None:
            raise ValueError("a nomination needs the nominee")
        if self.requester_relationship != "self" and not self.requester_name:
            raise ValueError("name the person asking on the patient's behalf")
        return self


class DataRequestTransition(BaseModel):
    to_status: Literal["in_review", "fulfilled", "rejected"]
    note: str | None = Field(default=None, max_length=2000)
    corrected_item_ids: list[uuid.UUID] | None = Field(default=None, max_length=50)
    # Erasure only: keep the restricted record past retention (medico-legal).
    legal_hold: bool = False


class DataRequestNote(BaseModel):
    note: str = Field(min_length=1, max_length=2000)


class DataRequestEventRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    at: datetime
    actor_user_id: uuid.UUID | None = None
    actor_role: str | None = None
    event: str
    from_status: str | None = None
    to_status: str | None = None
    note: str | None = None


class DataRequestRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    patient_id: uuid.UUID | None = None
    patient_ref: uuid.UUID
    facility_id: uuid.UUID | None = None
    patient_name: str | None = None
    patient_uhid: str | None = None
    kind: str
    status: str
    requester_relationship: str
    requester_name: str | None = None
    requester_contact: str | None = None
    verification_method: str
    details: str | None = None
    payload: dict | None = None
    received_at: datetime
    due_at: datetime
    due_basis: str
    overdue: bool = False
    closed_at: datetime | None = None
    resolution: str | None = None
    linked_item_ids: list[str] | None = None
    patient_restricted: bool = False
    retention_until: date | None = None
    created_at: datetime


class DataRequestDetail(DataRequestRead):
    events: list[DataRequestEventRead] = []


class DataRequestList(BaseModel):
    total: int
    items: list[DataRequestRead]


class TransitionResult(BaseModel):
    request: DataRequestRead
    result: dict[str, Any] = {}


class IncidentCreate(BaseModel):
    title: str = Field(min_length=3, max_length=200)
    description: str | None = Field(default=None, max_length=5000)
    category: str = Field(max_length=48)
    severity: Literal["low", "medium", "high", "critical"] = "medium"
    detected_at: datetime | None = None
    occurred_at: datetime | None = None
    personal_data_breach: bool = False
    affected_principals_estimate: int | None = Field(default=None, ge=0)
    data_categories: list[str] | None = Field(default=None, max_length=20)
    facility_id: uuid.UUID | None = None


class IncidentUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=3, max_length=200)
    description: str | None = Field(default=None, max_length=5000)
    category: str | None = Field(default=None, max_length=48)
    severity: Literal["low", "medium", "high", "critical"] | None = None
    status: Literal["open", "contained", "closed"] | None = None
    occurred_at: datetime | None = None
    personal_data_breach: bool | None = None
    affected_principals_estimate: int | None = Field(default=None, ge=0)
    data_categories: list[str] | None = Field(default=None, max_length=20)
    cert_in_reported_at: datetime | None = None
    cert_in_reference: str | None = Field(default=None, max_length=64)
    board_intimated_at: datetime | None = None
    board_report_at: datetime | None = None
    board_reference: str | None = Field(default=None, max_length=64)
    principals_notified_at: datetime | None = None
    principals_notified_count: int | None = Field(default=None, ge=0)
    principals_channel: Literal["sms", "letter", "in_person", "phone", "email", "other"] | None = None
    note: str | None = Field(default=None, max_length=2000)


class Obligation(BaseModel):
    obligation: str
    authority: str
    due_at: datetime | None = None
    due_rule: str
    done_at: datetime | None = None
    done: bool
    overdue: bool
    late: bool


class IncidentEventRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    at: datetime
    actor_user_id: uuid.UUID | None = None
    event: str
    note: str | None = None


class IncidentRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    facility_id: uuid.UUID | None = None
    title: str
    description: str | None = None
    category: str
    severity: str
    status: str
    detected_at: datetime
    occurred_at: datetime | None = None
    personal_data_breach: bool
    affected_principals_estimate: int | None = None
    data_categories: list[str] | None = None
    cert_in_due_at: datetime
    cert_in_reported_at: datetime | None = None
    cert_in_reference: str | None = None
    board_intimated_at: datetime | None = None
    board_report_due_at: datetime | None = None
    board_report_at: datetime | None = None
    board_reference: str | None = None
    principals_notified_at: datetime | None = None
    principals_notified_count: int | None = None
    principals_channel: str | None = None
    contained_at: datetime | None = None
    closed_at: datetime | None = None
    created_at: datetime
    obligations: list[Obligation] = []


class IncidentDetail(IncidentRead):
    events: list[IncidentEventRead] = []


class NotificationDue(Obligation):
    incident_id: uuid.UUID
    title: str
    severity: str
    seconds_left: int | None = None


class IncidentMeta(BaseModel):
    categories: list[str]
    cert_in_hours: int
    board_report_hours: int


class RetentionRunRequest(BaseModel):
    dry_run: bool = True


class CheckpointRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    from_seq: int
    through_seq: int
    row_count: int
    anchor_before: str
    anchor_after: str
    digest: str
    checkpoint_hash: str
    archive_key: str | None = None
    oldest_at: datetime | None = None
    newest_at: datetime | None = None
    created_at: datetime


class RetentionOverview(BaseModel):
    policy: list[dict[str, Any]]
    preview: dict[str, Any]
    checkpoints: list[CheckpointRead]
    restricted_records: int
    legal_holds: int


class NoticeRead(BaseModel):
    version: str
    language: str
    review_status: str
    languages: list[str]
    content: dict[str, Any]
