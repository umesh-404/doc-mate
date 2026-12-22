"""Waiting-room display tokens.

An unattended TV in the waiting hall cannot sign in, so an admin issues it a
long random token instead:

    POST   /departments/{department_id}/display-tokens  (admin) -> token, shown once
    GET    /departments/{department_id}/display-tokens  (admin) -> metadata only
    DELETE /display-tokens/{token_id}                   (admin) -> revoke
    GET    /display/{token}                              (public, rate-limited)

The public board carries token labels only (``MED-012``): never names, phone
numbers or triage scores. Tokens are 32 random bytes from :mod:`secrets`
(URL-safe base64); only their SHA-256 is stored, so a database leak does not
yield working tokens. Unknown, revoked and expired tokens all get the same 404.
"""

from __future__ import annotations

import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import Annotated

from fastapi import APIRouter, Body, Depends, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import ratelimit
from app.core.errors import api_error
from app.core.security import CurrentUser, require_action
from app.core.tokens import hash_token
from app.db.feedback_display_models import DisplayToken
from app.db.models import AuditAction, Department, Facility
from app.db.session import get_db
from app.governance import audited, record_access
from app.opd.queue import display_board
from app.schemas.clinical import (
    DisplayDepartment,
    DisplayTokenCreate,
    DisplayTokenCreated,
    DisplayTokenRead,
    PublicDisplay,
)

router = APIRouter(tags=["display"])

#: Random bytes per token (256 bits).
TOKEN_BYTES = 32
#: ``secrets.token_urlsafe(32)`` is 43 characters; anything far longer is junk.
_MAX_TOKEN_CHARS = 128


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(value: datetime | None) -> datetime | None:
    if value is None or value.tzinfo is not None:
        return value
    return value.replace(tzinfo=timezone.utc)


def _is_active(row: DisplayToken, now: datetime) -> bool:
    expires = _aware(row.expires_at)
    return row.revoked_at is None and expires is not None and expires > now


def _department(db: Session, department_id: uuid.UUID) -> Department:
    dept = db.get(Department, department_id)
    if dept is None:
        raise api_error(status.HTTP_404_NOT_FOUND, "department_not_found", "Department not found")
    return dept


def _read(row: DisplayToken, now: datetime) -> DisplayTokenRead:
    return DisplayTokenRead(
        id=row.id,
        department_id=row.department_id,
        label=row.label,
        created_at=row.created_at,
        expires_at=_aware(row.expires_at),
        revoked_at=_aware(row.revoked_at),
        active=_is_active(row, now),
    )


@router.post(
    "/departments/{department_id}/display-tokens",
    response_model=DisplayTokenCreated,
    status_code=status.HTTP_201_CREATED,
    dependencies=[
        require_action("display.manage"),
        audited(
            AuditAction.display_token_create,
            resource_type="department",
            resource_param="department_id",
        ),
    ],
)
def create_display_token(
    department_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    user: CurrentUser,
    payload: Annotated[DisplayTokenCreate | None, Body()] = None,
) -> DisplayTokenCreated:
    """Issue a display token. The token is returned once and never again."""
    payload = payload or DisplayTokenCreate()
    dept = _department(db, department_id)
    token = secrets.token_urlsafe(TOKEN_BYTES)
    row = DisplayToken(
        department_id=dept.id,
        token_hash=hash_token(token),
        label=(payload.label or "").strip() or None,
        created_by_user_id=user.id,
        expires_at=_now() + timedelta(days=payload.expires_in_days),
    )
    db.add(row)
    db.flush()
    record_access(
        db,
        actor=user,
        action=AuditAction.display_token_create,
        resource_type="display_token",
        resource_id=row.id,
        outcome=201,
    )
    db.commit()
    return DisplayTokenCreated(
        id=row.id,
        token=token,
        url_path=f"/display/{token}",
        expires_at=_aware(row.expires_at),
        label=row.label,
    )


@router.get(
    "/departments/{department_id}/display-tokens",
    response_model=list[DisplayTokenRead],
    dependencies=[
        require_action("display.manage"),
        audited(
            AuditAction.list_display_tokens,
            resource_type="department",
            resource_param="department_id",
        ),
    ],
)
def list_display_tokens(
    department_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
) -> list[DisplayTokenRead]:
    """Tokens issued for a department (metadata only, never the token)."""
    dept = _department(db, department_id)
    now = _now()
    rows = db.execute(
        select(DisplayToken)
        .where(DisplayToken.department_id == dept.id)
        .order_by(DisplayToken.created_at.desc(), DisplayToken.id)
    ).scalars()
    return [_read(r, now) for r in rows]


@router.delete(
    "/display-tokens/{token_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    dependencies=[
        require_action("display.manage"),
        audited(
            AuditAction.display_token_revoke,
            resource_type="display_token",
            resource_param="token_id",
        ),
    ],
)
def revoke_display_token(
    token_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    user: CurrentUser,
) -> Response:
    """Revoke a token at once (idempotent). The screen gets 404 on its next poll."""
    row = db.get(DisplayToken, token_id)
    if row is None:
        raise api_error(status.HTTP_404_NOT_FOUND, "display_token_not_found", "Display token not found")
    if row.revoked_at is None:
        row.revoked_at = _now()
        db.add(row)
    record_access(
        db,
        actor=user,
        action=AuditAction.display_token_revoke,
        resource_type="display_token",
        resource_id=row.id,
        outcome=204,
    )
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def _invalid_token():
    return api_error(status.HTTP_404_NOT_FOUND, "display_token_invalid", "Display not found")


@router.get(
    "/display/{token}",
    response_model=PublicDisplay,
    dependencies=[ratelimit.rate_limit("display", "rate_limit_display", per="ip")],
)
def public_display(
    token: str,
    response: Response,
    db: Annotated[Session, Depends(get_db)],
) -> PublicDisplay:
    """Public waiting-room board for the token's department.

    No sign-in: the token is the credential. Returns token labels only.
    """
    if not token or len(token) > _MAX_TOKEN_CHARS:
        raise _invalid_token()
    row = db.execute(
        select(DisplayToken).where(DisplayToken.token_hash == hash_token(token))
    ).scalar_one_or_none()
    now = _now()
    if row is None or not _is_active(row, now):
        raise _invalid_token()
    dept = db.get(Department, row.department_id)
    facility = db.get(Facility, dept.facility_id) if dept is not None else None
    if dept is None or not dept.is_active or facility is None or not facility.is_active:
        raise _invalid_token()
    board = display_board(db, dept)
    response.headers["Cache-Control"] = "no-store"
    return PublicDisplay(
        department=DisplayDepartment(name=dept.name),
        now_serving=list(board["now_serving"]),
        next=list(board["up_next"]),
        updated_at=now,
    )
