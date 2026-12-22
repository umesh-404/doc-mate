"""Administration: staff accounts and audit-trail integrity (admin role only).

    GET  /admin/users
    POST /admin/users                         -> {user, temporary_password}
    POST /admin/users/{user_id}/deactivate
    POST /admin/users/{user_id}/reactivate
    POST /admin/users/{user_id}/reset-password -> {user, temporary_password}
    POST /admin/users/{user_id}/unlock
    POST /admin/users/{user_id}/role          {role}
    POST /admin/users/{user_id}/reset-mfa
    GET  /admin/audit/verify

Every change writes an audit row in the same transaction as the change.
Temporary passwords are returned exactly once and force a change at the next
sign-in. An admin cannot deactivate or demote themselves, and the last active
admin cannot be removed, so the system can never be left without one.
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Body, Depends, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import api_error
from app.core.passwords import generate_temporary_password, hash_password
from app.core.security import require_action, revoke_user_sessions, utcnow
from app.db.models import AuditAction, User, UserRole
from app.db.session import get_db
from app.governance.audit import record_access, verify_chain
from app.schemas.user import (
    AdminUserCreate,
    AdminUserCreated,
    AdminUserRead,
    PasswordReset,
    RoleChange,
)

router = APIRouter(prefix="/admin", tags=["admin"])

DbSession = Annotated[Session, Depends(get_db)]
AdminUser = Annotated[User, require_action("admin.users")]


def _target(db: Session, user_id: uuid.UUID) -> User:
    user = db.get(User, user_id)
    if user is None:
        raise api_error(status.HTTP_404_NOT_FOUND, "user_not_found", "User not found")
    return user


def _active_admins(db: Session) -> int:
    return db.execute(
        select(func.count())
        .select_from(User)
        .where(User.role == UserRole.admin)
        .where(User.is_active.is_(True))
    ).scalar_one()


def _audit(db: Session, actor: User, action: AuditAction, target: User, **details) -> None:
    record_access(
        db,
        actor=actor,
        action=action,
        resource_type="user",
        resource_id=target.id,
        reason="admin_action",
        details=details or None,
    )


@router.get("/users", response_model=list[AdminUserRead])
def list_users(admin: AdminUser, db: DbSession) -> list[User]:
    users = list(db.execute(select(User).order_by(User.created_at)).scalars())
    record_access(db, actor=admin, action=AuditAction.list_users, resource_type="user")
    db.commit()
    return users


@router.post("/users", response_model=AdminUserCreated, status_code=status.HTTP_201_CREATED)
def create_user(
    admin: AdminUser, db: DbSession, payload: Annotated[AdminUserCreate, Body()]
) -> AdminUserCreated:
    email = payload.email.strip().lower()
    exists = db.execute(
        select(User.id).where(func.lower(User.email) == email)
    ).first()
    if exists:
        raise api_error(status.HTTP_409_CONFLICT, "email_taken", "A user with this email exists")
    temporary = generate_temporary_password()
    user = User(
        id=uuid.uuid4(),
        email=email,
        full_name=payload.full_name.strip(),
        role=payload.role,
        hashed_password=hash_password(temporary),
        is_active=True,
        must_change_password=True,
        failed_login_count=0,
        mfa_enabled=False,
    )
    db.add(user)
    db.flush()
    _audit(db, admin, AuditAction.user_create, user, role=payload.role)
    db.commit()
    db.refresh(user)
    return AdminUserCreated(user=AdminUserRead.model_validate(user), temporary_password=temporary)


@router.post("/users/{user_id}/deactivate", response_model=AdminUserRead)
def deactivate_user(user_id: uuid.UUID, admin: AdminUser, db: DbSession) -> User:
    user = _target(db, user_id)
    if user.id == admin.id:
        raise api_error(status.HTTP_409_CONFLICT, "cannot_modify_self", "You cannot deactivate yourself")
    if user.role == UserRole.admin and user.is_active and _active_admins(db) <= 1:
        raise api_error(status.HTTP_409_CONFLICT, "last_admin", "Cannot deactivate the last admin")
    user.is_active = False
    user.deactivated_at = utcnow()
    revoke_user_sessions(db, user.id, "deactivated")
    _audit(db, admin, AuditAction.user_deactivate, user)
    db.commit()
    db.refresh(user)
    return user


@router.post("/users/{user_id}/reactivate", response_model=AdminUserRead)
def reactivate_user(user_id: uuid.UUID, admin: AdminUser, db: DbSession) -> User:
    user = _target(db, user_id)
    user.is_active = True
    user.deactivated_at = None
    user.failed_login_count = 0
    user.locked_until = None
    _audit(db, admin, AuditAction.user_reactivate, user)
    db.commit()
    db.refresh(user)
    return user


@router.post("/users/{user_id}/reset-password", response_model=PasswordReset)
def reset_password(user_id: uuid.UUID, admin: AdminUser, db: DbSession) -> PasswordReset:
    user = _target(db, user_id)
    temporary = generate_temporary_password()
    user.hashed_password = hash_password(temporary)
    user.must_change_password = True
    user.password_changed_at = utcnow()
    user.failed_login_count = 0
    user.locked_until = None
    revoke_user_sessions(db, user.id, "admin")
    _audit(db, admin, AuditAction.user_password_reset, user)
    db.commit()
    db.refresh(user)
    return PasswordReset(user=AdminUserRead.model_validate(user), temporary_password=temporary)


@router.post("/users/{user_id}/unlock", response_model=AdminUserRead)
def unlock_user(user_id: uuid.UUID, admin: AdminUser, db: DbSession) -> User:
    user = _target(db, user_id)
    user.failed_login_count = 0
    user.locked_until = None
    _audit(db, admin, AuditAction.user_unlock, user)
    db.commit()
    db.refresh(user)
    return user


@router.post("/users/{user_id}/role", response_model=AdminUserRead)
def change_role(
    user_id: uuid.UUID,
    admin: AdminUser,
    db: DbSession,
    payload: Annotated[RoleChange, Body()],
) -> User:
    user = _target(db, user_id)
    if user.id == admin.id:
        raise api_error(status.HTTP_409_CONFLICT, "cannot_modify_self", "You cannot change your own role")
    old = user.role
    if old == payload.role:
        return user
    if old == UserRole.admin and user.is_active and _active_admins(db) <= 1:
        raise api_error(status.HTTP_409_CONFLICT, "last_admin", "Cannot demote the last admin")
    user.role = payload.role
    # A role change re-scopes everything: end existing sessions.
    revoke_user_sessions(db, user.id, "admin")
    _audit(db, admin, AuditAction.user_role_change, user, old_role=old, new_role=payload.role)
    db.commit()
    db.refresh(user)
    return user


@router.post("/users/{user_id}/reset-mfa", response_model=AdminUserRead)
def reset_mfa(user_id: uuid.UUID, admin: AdminUser, db: DbSession) -> User:
    user = _target(db, user_id)
    user.mfa_enabled = False
    user.mfa_secret_encrypted = None
    user.mfa_pending_secret_encrypted = None
    user.mfa_last_step = None
    revoke_user_sessions(db, user.id, "admin")
    _audit(db, admin, AuditAction.user_mfa_reset, user)
    db.commit()
    db.refresh(user)
    return user


@router.get("/audit/verify")
def verify_audit_chain(
    db: DbSession, admin: Annotated[User, require_action("audit.verify")]
) -> dict:
    """Recompute the audit hash chain; ``ok=false`` names the first bad row."""
    result = verify_chain(db)
    record_access(
        db,
        actor=admin,
        action=AuditAction.audit_verify,
        resource_type="audit_log",
        details={"status": "ok" if result["ok"] else "broken", "count": result["checked"]},
    )
    db.commit()
    return result
