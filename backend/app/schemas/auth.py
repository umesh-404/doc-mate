"""Auth request/response schemas (contract: docs/api/auth-admin.md)."""

from __future__ import annotations

import uuid

from pydantic import BaseModel, ConfigDict, Field

from app.db.models import UserRole


class LoginRequest(BaseModel):
    """JSON login body. OAuth2 form logins are also accepted by the endpoint."""

    # Plain str: staff handles like "reception@demo" are not RFC addresses.
    email: str = Field(min_length=1, max_length=255)
    password: str = Field(min_length=1, max_length=1024)
    totp_code: str | None = Field(default=None, max_length=16)


class AuthUser(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: str
    full_name: str | None = None
    role: UserRole
    must_change_password: bool = False
    mfa_enabled: bool = False
    # True when the role requires MFA (enrolment is forced if not enabled).
    mfa_required: bool = False


class LoginResponse(BaseModel):
    user: AuthUser
    # Present only for OAuth2 form logins (CLI, scripts, the docs UI). Browser
    # logins (JSON) get httpOnly cookies and no token in the body.
    access_token: str | None = None
    token_type: str | None = None
    role: UserRole | None = None


class TokenResponse(BaseModel):
    """Legacy shape kept for importers."""

    access_token: str
    token_type: str = "bearer"
    role: UserRole


class ChangePasswordRequest(BaseModel):
    current_password: str = Field(min_length=1, max_length=1024)
    new_password: str = Field(min_length=1, max_length=1024)


class MfaSetupRequest(BaseModel):
    #: Re-authentication: a live session alone must not enrol an authenticator.
    password: str = Field(min_length=1, max_length=1024)


class MfaSetupResponse(BaseModel):
    otpauth_uri: str
    secret: str


class MfaVerifyRequest(BaseModel):
    code: str = Field(min_length=6, max_length=16)


class MfaDisableRequest(BaseModel):
    password: str = Field(min_length=1, max_length=1024)
    code: str = Field(min_length=6, max_length=16)


class OkResponse(BaseModel):
    ok: bool = True
