"""Access audit trail (DPDP Act 2023, "who saw what, and why").

Design rules, non-negotiable (PROJECT.md sections 4.6 and 10):

* **No patient content.** An audit row carries only opaque ids (actor, patient,
  resource), the actor's role, an enum action, the HTTP outcome, a break-glass
  flag, a *coded* reason and allow-listed coded details. Free text supplied by
  a caller is normalized to a code from :data:`ACCESS_REASONS` before storage.
* **Fail closed, same transaction.** :func:`record_access` adds the row to the
  caller's session and flushes; it never commits on its own and it raises
  :class:`AuditWriteError` if the row cannot be written. A write action and its
  audit row therefore commit (or roll back) together, and a read whose audit
  row cannot be committed is answered with a 500 instead of the data. Call it
  immediately before the commit: on Postgres it takes the chain lock, which is
  held until that transaction ends.
* **Outcome after the handler.** The :func:`audited` dependency runs its audit
  write after the route handler has finished and *before* the response is
  sent (``Depends(scope="function")``, FastAPI >= 0.121), recording the real
  status code (200, 403, 404...).
* **Tamper evident.** Rows are hash-chained (:mod:`app.governance.audit_chain`)
  and, on Postgres, protected by an append-only trigger (migration 0004).
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Iterator
from datetime import datetime, timezone
from typing import Any

from fastapi import Depends, HTTPException, Request
from sqlalchemy import func, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.request_context import get_request_context
from app.db.models import AuditAction, AuditLog, User
from app.governance.audit_chain import GENESIS_HASH, compute_row_hash, verify_rows

logger = logging.getLogger("docmate.governance.audit")

# Maximum rows returned by any audit read helper.
MAX_AUDIT_ROWS = 200

#: Advisory-lock key serialising chain appends on Postgres ("DMAUDIT1").
AUDIT_CHAIN_LOCK_KEY = 0x444D415544495431 & 0x7FFFFFFFFFFFFFFF

#: ``Session.info`` key listing actions already audited in this transaction.
_RECORDED_KEY = "docmate_audited_actions"

# ---------------------------------------------------------------------------
# Coded reasons — the ONLY strings that may be persisted in ``AuditLog.reason``.
# A closed vocabulary is what makes the "no PHI in the audit trail" guarantee
# structural rather than aspirational.
# ---------------------------------------------------------------------------
ACCESS_REASONS: tuple[str, ...] = (
    "routine_care",
    "emergency_care",
    "patient_unconscious",
    "consent_unavailable",
    "patient_request",
    "quality_review",
    "administrative",
    "other",
)
#: Fallback used when a caller supplies a reason outside the vocabulary.
FALLBACK_REASON = "other"

#: Security-event reason codes (auth/admin rows), also closed.
SECURITY_REASONS: tuple[str, ...] = (
    "invalid_credentials",
    "account_locked",
    "account_inactive",
    "mfa_required",
    "mfa_invalid",
    "refresh_reuse",
    "self_service",
    "admin_action",
)

#: Keys allowed in ``AuditLog.details``; values must be short codes or numbers.
DETAIL_KEYS: frozenset[str] = frozenset(
    {
        "old_role", "new_role", "role", "scope", "mode", "count", "kind", "status",
        # data rights / retention (0008)
        "from_seq", "through_seq", "record_class", "channel",
    }
)


class AuditWriteError(RuntimeError):
    """The audit row could not be written; the audited action must not proceed."""


def normalize_reason(reason: str | None) -> str | None:
    """Map arbitrary caller input onto a coded reason, or ``None``.

    Anything not in :data:`ACCESS_REASONS` (or the security vocabulary) becomes
    :data:`FALLBACK_REASON`, so free text (which could contain patient
    content) is never persisted.
    """
    if reason is None:
        return None
    code = str(reason).strip().lower().replace(" ", "_").replace("-", "_")
    if not code:
        return None
    if code in ACCESS_REASONS or code in SECURITY_REASONS:
        return code
    return FALLBACK_REASON


def _clean_details(details: dict[str, Any] | None) -> dict[str, Any] | None:
    if not details:
        return None
    out: dict[str, Any] = {}
    for key, value in details.items():
        if key not in DETAIL_KEYS:
            continue
        if isinstance(value, bool) or isinstance(value, int):
            out[key] = value
        elif value is not None:
            out[key] = str(getattr(value, "value", value))[:32]
    return out or None


def _actor_fields(actor: Any) -> tuple[uuid.UUID | None, str | None]:
    """Extract ``(user_id, role)`` from a User-like object, defensively."""
    if actor is None:
        return None, None
    actor_id = getattr(actor, "id", None)
    role = getattr(actor, "role", None)
    role_value = getattr(role, "value", role)
    return actor_id, (str(role_value) if role_value is not None else None)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _chain_tail(db: Session) -> tuple[int, str]:
    """Lock the chain (Postgres) and return ``(last_seq, last_hash)``."""
    bind = db.get_bind()
    if bind.dialect.name == "postgresql":
        db.execute(
            text("SELECT pg_advisory_xact_lock(:key)"), {"key": AUDIT_CHAIN_LOCK_KEY}
        )
    row = db.execute(
        select(AuditLog.seq, AuditLog.row_hash)
        .where(AuditLog.seq.is_not(None))
        .order_by(AuditLog.seq.desc())
        .limit(1)
    ).first()
    if row is None:
        return 0, GENESIS_HASH
    return int(row[0]), row[1] or GENESIS_HASH


# ---------------------------------------------------------------------------
# Write
# ---------------------------------------------------------------------------
def record_access(
    db: Session,
    *,
    actor: Any = None,
    action: AuditAction | str,
    resource_type: str | None = None,
    resource_id: uuid.UUID | None = None,
    patient_id: uuid.UUID | None = None,
    break_glass: bool = False,
    reason: str | None = None,
    outcome: int | None = 200,
    details: dict[str, Any] | None = None,
) -> AuditLog:
    """Append one chained audit row to ``db``'s current transaction.

    Flushes but does not commit: the caller commits it together with the
    action it records. Raises :class:`AuditWriteError` on any failure, so an
    action whose audit row cannot be written is not carried out.
    """
    try:
        actor_user_id, actor_role = _actor_fields(actor)
        act = action if isinstance(action, AuditAction) else AuditAction(str(action))
        ctx = get_request_context()
        last_seq, last_hash = _chain_tail(db)
        now = _now()
        entry = AuditLog(
            id=uuid.uuid4(),
            seq=last_seq + 1,
            created_at=now,
            updated_at=now,
            actor_user_id=actor_user_id if isinstance(actor_user_id, uuid.UUID) else None,
            actor_role=actor_role[:32] if actor_role else None,
            action=act,
            # resource_type is a table/kind label, never content.
            resource_type=(str(resource_type)[:64] if resource_type else None),
            resource_id=resource_id,
            patient_id=patient_id,
            break_glass=bool(break_glass),
            reason=normalize_reason(reason),
            outcome=int(outcome) if outcome is not None else None,
            request_id=(ctx.request_id or None),
            client_ip=(ctx.client_ip or None),
            user_agent=((ctx.user_agent or "")[:256] or None),
            details=_clean_details(details),
            prev_hash=last_hash,
        )
        entry.row_hash = compute_row_hash(last_hash, entry)
        db.add(entry)
        db.flush()
        recorded = db.info.setdefault(_RECORDED_KEY, set())
        recorded.add(act.value)
        return entry
    except Exception as exc:
        logger.error(
            "audit write failed action=%s patient_id=%s",
            getattr(action, "value", action),
            patient_id,
        )
        raise AuditWriteError("audit write failed") from exc


def already_recorded(db: Session, action: AuditAction) -> bool:
    return action.value in db.info.get(_RECORDED_KEY, set())


def _clear_recorded(db: Session) -> None:
    db.info.pop(_RECORDED_KEY, None)


# ---------------------------------------------------------------------------
# FastAPI dependency factory
# ---------------------------------------------------------------------------
def audited(
    action: AuditAction,
    *,
    resource_type: str | None = None,
    patient_param: str = "patient_id",
    resource_param: str | None = None,
):
    """A ``Depends`` that audits one access to the decorated route.

    Use it directly in ``dependencies=[...]`` (it already *is* a ``Depends``)::

        @router.get(
            "/{patient_id}",
            dependencies=[audited(AuditAction.view_patient, resource_type="patient")],
        )

    After the handler returns (and before the response is sent) one row is
    written with the outcome status code and committed. If the handler raised
    an ``HTTPException`` (403, 404...) the request's pending changes are rolled
    back and a row with that status is committed instead. If the audit commit
    fails, the client gets a 500 and never sees the data (fail closed).

    Write handlers that already called :func:`record_access` for this action
    inside their own transaction are not audited twice.

    ``request.state.audit_patient_id`` / ``audit_resource_id`` let a handler
    name a patient or resource that is not a path parameter.
    """
    # Imported lazily to keep this module importable without the app wiring.
    from app.core.security import get_current_user
    from app.db.session import get_db

    # NOTE: dependencies are declared as *default values*, not via
    # ``Annotated[...]``: with ``from __future__ import annotations`` the
    # locally imported names would not resolve and FastAPI would silently turn
    # them into required query parameters.
    def _dependency(
        request: Request,
        user: User = Depends(get_current_user),
        db: Session = Depends(get_db),
    ):
        def _ids() -> tuple[uuid.UUID | None, uuid.UUID | None]:
            params = request.path_params or {}
            patient_id = _as_uuid(params.get(patient_param)) or _as_uuid(
                getattr(request.state, "audit_patient_id", None)
            )
            resource_id = (
                _as_uuid(params.get(resource_param)) if resource_param else None
            ) or _as_uuid(getattr(request.state, "audit_resource_id", None))
            if resource_id is None and resource_param is None and resource_type == "patient":
                resource_id = patient_id
            return patient_id, resource_id

        def _write(outcome: int) -> None:
            patient_id, resource_id = _ids()
            record_access(
                db,
                actor=user,
                action=action,
                resource_type=resource_type,
                resource_id=resource_id,
                patient_id=patient_id,
                outcome=outcome,
            )
            db.commit()

        _clear_recorded(db)
        try:
            yield
        except HTTPException as exc:
            db.rollback()
            _write(exc.status_code)
            raise
        except AuditWriteError:
            db.rollback()
            raise
        except Exception:
            db.rollback()
            _write(500)
            raise
        else:
            if already_recorded(db, action):
                db.commit()
                return
            route = request.scope.get("route")
            status_code = getattr(route, "status_code", None) or 200
            try:
                _write(int(status_code))
            except Exception:
                db.rollback()
                raise

    return Depends(_dependency, scope="function")


def _as_uuid(value: Any) -> uuid.UUID | None:
    if value is None:
        return None
    if isinstance(value, uuid.UUID):
        return value
    try:
        return uuid.UUID(str(value))
    except (ValueError, AttributeError, TypeError):
        return None


# ---------------------------------------------------------------------------
# Read
# ---------------------------------------------------------------------------
def get_patient_access_history(
    db: Session, patient_id: uuid.UUID, *, limit: int = MAX_AUDIT_ROWS
) -> list[AuditLog]:
    """Most-recent-first access history for one patient (capped)."""
    stmt = (
        select(AuditLog)
        .where(AuditLog.patient_id == patient_id)
        .order_by(AuditLog.created_at.desc(), AuditLog.seq.desc())
        .limit(max(1, min(int(limit), MAX_AUDIT_ROWS)))
    )
    return list(db.execute(stmt).scalars().all())


def get_recent_access(db: Session, *, limit: int = 50) -> list[AuditLog]:
    """Most-recent-first hospital-wide access history (capped)."""
    stmt = (
        select(AuditLog)
        .order_by(AuditLog.created_at.desc(), AuditLog.seq.desc())
        .limit(max(1, min(int(limit), MAX_AUDIT_ROWS)))
    )
    return list(db.execute(stmt).scalars().all())


def resolve_actor_names(
    db: Session, entries: list[AuditLog]
) -> dict[uuid.UUID, str | None]:
    """Look up display names for the actors in ``entries``.

    Staff names are not patient data; they are resolved at read time and never
    stored on the audit row.
    """
    ids = {e.actor_user_id for e in entries if e.actor_user_id is not None}
    if not ids:
        return {}
    try:
        rows = db.execute(select(User).where(User.id.in_(ids))).scalars().all()
        return {u.id: u.full_name for u in rows}
    except SQLAlchemyError:  # pragma: no cover - name resolution is best-effort
        return {}


def iter_audit_entries(
    db: Session, entries: list[AuditLog]
) -> Iterator[dict[str, Any]]:
    """Render audit rows into the API's ``AuditEntry`` shape."""
    names = resolve_actor_names(db, entries)
    for e in entries:
        yield {
            "id": e.id,
            "at": e.created_at or datetime.now(timezone.utc),
            "actor_user_id": e.actor_user_id,
            "actor_name": names.get(e.actor_user_id) if e.actor_user_id else None,
            "actor_role": e.actor_role,
            "action": e.action,
            "resource_type": e.resource_type,
            "resource_id": e.resource_id,
            "break_glass": bool(e.break_glass),
            "reason": e.reason,
            "outcome": e.outcome,
        }


def verify_chain(db: Session, *, batch_size: int = 1000) -> dict[str, Any]:
    """Recompute the whole hash chain and report the first break, if any."""

    def _rows() -> Iterator[AuditLog]:
        last = 0
        while True:
            batch = list(
                db.execute(
                    select(AuditLog)
                    .where(AuditLog.seq > last)
                    .order_by(AuditLog.seq.asc())
                    .limit(batch_size)
                ).scalars()
            )
            if not batch:
                return
            yield from batch
            last = batch[-1].seq

    from app.db.compliance_models import AuditCheckpoint

    checkpoints = list(db.execute(select(AuditCheckpoint)).scalars())
    result = verify_rows(_rows(), checkpoints)
    unchained = db.execute(
        select(func.count()).select_from(AuditLog).where(AuditLog.seq.is_(None))
    ).scalar_one()
    total = db.execute(select(func.count()).select_from(AuditLog)).scalar_one()
    if result["ok"] and unchained:
        result = {**result, "ok": False, "problem": "unchained_row"}
    result["total_rows"] = int(total)
    return result
