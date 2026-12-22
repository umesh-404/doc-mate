"""Authentication-state tables (migration 0004).

Kept apart from :mod:`app.db.models` (the clinical/FHIR-aligned schema) so the
security layer can evolve without touching clinical tables.

* :class:`AuthSession` is one login. Access tokens carry its id (``sid``), so
  logging out, an admin deactivation or a detected refresh-token reuse ends
  every token of that login at once, and idle expiry is enforced server-side.
* :class:`RefreshToken` is one issued refresh token. Only a SHA-256 of the
  token is stored. Each refresh marks the presented token used and issues a
  replacement in the same family (the session); presenting a used token again
  is treated as theft and revokes the whole family.
* :class:`RateLimitHit` is a fixed-window counter shared by every API worker.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, String, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class AuthSession(Base):
    __tablename__ = "auth_sessions"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    last_activity_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    # Hard upper bound regardless of activity (REFRESH_TOKEN_DAYS).
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    revoked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # Coded: logout | idle | reuse_detected | admin | password_change | deactivated
    revoked_reason: Mapped[str | None] = mapped_column(String(32), nullable=True)
    # Whether the login passed a TOTP check.
    mfa_verified: Mapped[bool] = mapped_column(default=False, nullable=False)
    client_ip: Mapped[str | None] = mapped_column(String(45), nullable=True)
    user_agent: Mapped[str | None] = mapped_column(String(256), nullable=True)


class RefreshToken(Base):
    __tablename__ = "refresh_tokens"

    # The token's ``jti`` claim.
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    session_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("auth_sessions.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    token_hash: Mapped[str] = mapped_column(
        String(64), unique=True, index=True, nullable=False
    )
    # Signing key id the token was issued under.
    kid: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    used_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    replaced_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    revoked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class RateLimitHit(Base):
    __tablename__ = "rate_limit_hits"

    # "<scope>:<identity-hash>:<window-index>"
    key: Mapped[str] = mapped_column(String(200), primary_key=True)
    count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), index=True, nullable=False
    )
