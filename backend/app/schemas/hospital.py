"""Schemas for facilities, departments, staff assignments and duplicate checks."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

RoleContext = Literal["reception", "doctor", "nurse", "records", "admin"]


class FacilityCreate(BaseModel):
    name: str = Field(min_length=2, max_length=255)
    code: str = Field(min_length=2, max_length=32, pattern=r"^[A-Za-z0-9_-]+$")
    hfr_id: str | None = Field(default=None, max_length=64)
    state: str | None = Field(default=None, max_length=64)
    district: str | None = Field(default=None, max_length=64)
    timezone: str = Field(default="Asia/Kolkata", max_length=64)


class FacilityUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=255)
    hfr_id: str | None = Field(default=None, max_length=64)
    state: str | None = Field(default=None, max_length=64)
    district: str | None = Field(default=None, max_length=64)
    timezone: str | None = Field(default=None, max_length=64)
    is_active: bool | None = None


class FacilityRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    code: str
    hfr_id: str | None = None
    state: str | None = None
    district: str | None = None
    timezone: str
    is_active: bool
    created_at: datetime


class DepartmentCreate(BaseModel):
    name: str = Field(min_length=2, max_length=255)
    code: str = Field(min_length=1, max_length=32, pattern=r"^[A-Za-z0-9_-]+$")
    token_prefix: str | None = Field(default=None, max_length=16)


class DepartmentUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=255)
    token_prefix: str | None = Field(default=None, max_length=16)
    is_active: bool | None = None


class DepartmentRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    facility_id: uuid.UUID
    name: str
    code: str
    token_prefix: str | None = None
    is_active: bool


class StaffAssignmentCreate(BaseModel):
    user_id: uuid.UUID
    facility_id: uuid.UUID
    department_id: uuid.UUID | None = None
    role_context: RoleContext


class StaffAssignmentRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    user_id: uuid.UUID
    facility_id: uuid.UUID
    department_id: uuid.UUID | None = None
    role_context: str
    is_active: bool
    created_at: datetime


class DuplicateCheckRequest(BaseModel):
    full_name: str | None = Field(default=None, max_length=255)
    date_of_birth: date | None = None
    age: int | None = Field(default=None, ge=0, le=150)
    phone: str | None = Field(default=None, max_length=32)
    abha_id: str | None = Field(default=None, max_length=32)
    uhid: str | None = Field(default=None, max_length=64)
    facility_id: uuid.UUID | None = None


class DuplicateCandidateRead(BaseModel):
    patient_id: uuid.UUID
    facility_id: uuid.UUID | None = None
    uhid: str | None = None
    full_name: str
    date_of_birth: date | None = None
    age: int | None = None
    phone_last4: str | None = None
    match: Literal["exact_abha", "exact_uhid", "likely", "possible"]
    score: int
    reasons: list[str] = []


class DuplicateCheckResponse(BaseModel):
    candidates: list[DuplicateCandidateRead]
    # True when the ABHA number is already registered at a facility the caller
    # cannot see. No details are returned for that patient.
    abha_registered_elsewhere: bool = False
