"""User schemas."""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.db.models import UserRole


class UserBase(BaseModel):
    # Plain str (not EmailStr): demo/staff logins use short handles like
    # "reception@demo" that are intentionally not RFC-valid addresses.
    email: str
    full_name: str | None = None
    role: UserRole


class UserCreate(UserBase):
    password: str


class UserRead(UserBase):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    is_active: bool
    created_at: datetime


class AdminUserRead(UserRead):
    must_change_password: bool = False
    mfa_enabled: bool = False
    failed_login_count: int = 0
    locked_until: datetime | None = None
    last_login_at: datetime | None = None
    deactivated_at: datetime | None = None


class AdminUserCreate(BaseModel):
    email: str = Field(min_length=3, max_length=255, pattern=r"^[^\s@]+@[^\s@]+$")
    full_name: str = Field(min_length=1, max_length=255)
    role: UserRole


class AdminUserCreated(BaseModel):
    user: AdminUserRead
    # Shown once; the user must change it at first sign-in.
    temporary_password: str


class RoleChange(BaseModel):
    role: UserRole


class PasswordReset(BaseModel):
    user: AdminUserRead
    temporary_password: str
