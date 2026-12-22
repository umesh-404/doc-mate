"""User routes. Account management lives in :mod:`app.api.admin`."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import require_action
from app.db.models import User
from app.db.session import get_db
from app.schemas.user import UserRead

router = APIRouter(prefix="/users", tags=["users"])


@router.get("", response_model=list[UserRead], dependencies=[require_action("users.list")])
def list_users(db: Annotated[Session, Depends(get_db)]) -> list[User]:
    return list(db.execute(select(User).order_by(User.created_at)).scalars().all())
