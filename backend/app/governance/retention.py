"""Retention engine: per-class periods, the purge job, audit checkpoints.

Record classes and their periods are in :func:`policy` (docs/COMPLIANCE.md
explains each source). The daily job (:func:`run_retention`, Procrastinate
task ``docmate.retention_purge``):

1. Hard-purges restricted patients whose ``retention_until`` has passed and
   who carry no ``legal_hold``, files first (app/governance/erasure.py). With
   ``RETENTION_PURGE_INACTIVE=true`` it also purges never-restricted patients
   past retention; that is off by default.
2. Purges audit rows older than the audit period (never under 365 days)
   without breaking the hash chain:

   * old rows are grouped into contiguous ``seq`` runs; the newest row is
     never purged, so the chain always has a live head;
   * each run is written to object storage as JSONL (when enabled), then an
     :class:`~app.db.compliance_models.AuditCheckpoint` records the run's
     boundaries, the hash before it (``anchor_before``), its last hash
     (``anchor_after``) and a digest of every purged hash, chained to the
     previous checkpoint;
   * the rows are deleted: on Postgres only through the SECURITY DEFINER
     function ``audit_logs_purge_range`` from migration 0008, whose trigger
     refuses any row younger than 365 days or not covered by a checkpoint;
   * an ``audit_purge`` audit row records the range and count. No audit row
     is ever deleted silently.

   ``verify_chain`` bridges each purged range with its checkpoint, so
   ``GET /admin/audit/verify`` stays green and still detects any edit.
"""

from __future__ import annotations

import json
import logging
import uuid
from collections.abc import Callable
from datetime import date, datetime, timedelta, timezone
from typing import Any

from sqlalchemy import delete, func, select, text
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.compliance_models import AuditCheckpoint
from app.db.models import AuditAction, AuditLog, Patient
from app.governance.audit import record_access
from app.governance.audit_chain import GENESIS_HASH, canonical, checkpoint_hash, range_digest
from app.governance.erasure import compute_retention_until, hard_purge_patient

logger = logging.getLogger("docmate.governance.retention")

#: Hard floor for the audit trail: DPDP Rules 6 and 8(3) (one year) also
#: cover the CERT-In 180-day rule. Mirrored in the 0008 trigger.
AUDIT_FLOOR_DAYS = 365
#: CERT-In Directions 2022: ICT logs for a rolling 180 days, in India.
APP_LOG_FLOOR_DAYS = 180
PATIENT_BATCH = 200


def _now() -> datetime:
    return datetime.now(timezone.utc)


def audit_retention_days() -> int:
    return max(AUDIT_FLOOR_DAYS, int(settings.retention_audit_days))


def policy() -> list[dict[str, Any]]:
    """The retention table the admin screen and docs show."""
    return [
        {
            "record_class": "opd_record",
            "period": f"{max(1, settings.retention_opd_years)} years from last contact",
            "days": max(1, settings.retention_opd_years) * 365,
            "source": "IMC (Professional Conduct, Etiquette and Ethics) Regulations 2002, reg. 1.3.1 "
            "(3 years minimum); state rules, NABH and medico-legal holds may require longer",
            "enforced_by": "retention job (restricted records; inactive records only if enabled)",
        },
        {
            "record_class": "documents",
            "period": f"{max(1, settings.retention_document_years)} years from last contact",
            "days": max(1, settings.retention_document_years) * 365,
            "source": "Part of the medical record (as above); object-storage files deleted with the record",
            "enforced_by": "retention job",
        },
        {
            "record_class": "derived_data",
            "period": "deleted at erasure; rebuilt on demand otherwise",
            "days": 0,
            "source": "DPDP Act s.8(7): not needed once the purpose is served",
            "enforced_by": "erasure fulfilment",
        },
        {
            "record_class": "audit_log",
            "period": f"{audit_retention_days()} days",
            "days": audit_retention_days(),
            "source": "DPDP Rules 2025 rules 6 and 8(3) (one year minimum); CERT-In Directions 2022 "
            "(180 days); floor enforced in code and in the database trigger",
            "enforced_by": "retention job with hash-chain checkpoints",
        },
        {
            "record_class": "application_logs",
            "period": f"{max(APP_LOG_FLOOR_DAYS, settings.retention_app_log_days)} days",
            "days": max(APP_LOG_FLOOR_DAYS, settings.retention_app_log_days),
            "source": "CERT-In Directions 2022 direction (iv): rolling 180 days, within India",
            "enforced_by": "log shipper configuration (not in the database)",
        },
        {
            "record_class": "backups",
            "period": "per backup schedule; see docs/COMPLIANCE.md",
            "days": None,
            "source": "Purged records survive in backups until those expire; restores must re-run the purge",
            "enforced_by": "operations (documented only)",
        },
    ]


def _aware(value: datetime | None) -> datetime | None:
    if value is None or value.tzinfo is not None:
        return value
    return value.replace(tzinfo=timezone.utc)


# ---------------------------------------------------------------------------
# Patients
# ---------------------------------------------------------------------------
def due_patients(db: Session, today: date) -> list[Patient]:
    stmt = (
        select(Patient)
        .where(
            Patient.restricted_at.is_not(None),
            Patient.retention_until.is_not(None),
            Patient.retention_until < today,
            Patient.legal_hold.is_(False),
        )
        .limit(PATIENT_BATCH)
    )
    found = list(db.execute(stmt).scalars())
    if settings.retention_purge_inactive and len(found) < PATIENT_BATCH:
        for patient in db.execute(
            select(Patient)
            .where(Patient.restricted_at.is_(None), Patient.legal_hold.is_(False))
            .order_by(Patient.created_at)
            .limit(PATIENT_BATCH * 5)
        ).scalars():
            if compute_retention_until(db, patient) < today:
                found.append(patient)
                if len(found) >= PATIENT_BATCH:
                    break
    return found


# ---------------------------------------------------------------------------
# Audit rows
# ---------------------------------------------------------------------------
def _old_runs(db: Session, cutoff: datetime) -> list[tuple[int, int]]:
    """Contiguous seq runs of rows older than ``cutoff`` (newest row excluded)."""
    head = db.execute(select(func.max(AuditLog.seq))).scalar()
    if head is None:
        return []
    seqs = list(
        db.execute(
            select(AuditLog.seq)
            .where(AuditLog.seq.is_not(None), AuditLog.created_at < cutoff, AuditLog.seq < head)
            .order_by(AuditLog.seq)
        ).scalars()
    )
    runs: list[tuple[int, int]] = []
    for seq in seqs:
        if runs and seq == runs[-1][1] + 1:
            runs[-1] = (runs[-1][0], seq)
        else:
            runs.append((seq, seq))
    return runs


def _jsonl(rows: list[AuditLog]) -> bytes:
    lines = []
    for row in rows:
        record = json.loads(canonical(row))
        record.update(prev_hash=row.prev_hash, row_hash=row.row_hash)
        lines.append(json.dumps(record, sort_keys=True, separators=(",", ":")))
    return ("\n".join(lines) + "\n").encode("utf-8")


def purge_audit_range(
    db: Session,
    from_seq: int,
    through_seq: int,
    *,
    put_object: Callable[[str, bytes, str | None], None] | None = None,
) -> AuditCheckpoint:
    """Checkpoint, archive and delete one run. Does not commit."""
    rows = list(
        db.execute(
            select(AuditLog)
            .where(AuditLog.seq >= from_seq, AuditLog.seq <= through_seq)
            .order_by(AuditLog.seq)
        ).scalars()
    )
    if not rows or rows[0].seq != from_seq or rows[-1].seq != through_seq or len(rows) != through_seq - from_seq + 1:
        raise RuntimeError("audit purge range is not contiguous")
    floor = _now() - timedelta(days=AUDIT_FLOOR_DAYS)
    if any((_aware(r.created_at) or _now()) >= floor for r in rows):
        raise RuntimeError("audit rows younger than the retention floor")

    archive_key = None
    if settings.audit_archive_before_purge and put_object is not None:
        archive_key = f"audit-archive/{from_seq:012d}-{through_seq:012d}.jsonl"
        put_object(archive_key, _jsonl(rows), "application/x-ndjson")

    last = db.execute(
        select(AuditCheckpoint).order_by(AuditCheckpoint.through_seq.desc()).limit(1)
    ).scalar_one_or_none()
    cp = AuditCheckpoint(
        id=uuid.uuid4(),
        from_seq=from_seq,
        through_seq=through_seq,
        anchor_before=rows[0].prev_hash or GENESIS_HASH,
        anchor_after=rows[-1].row_hash,
        row_count=len(rows),
        digest=range_digest(r.row_hash for r in rows),
        oldest_at=rows[0].created_at,
        newest_at=rows[-1].created_at,
        archive_key=archive_key,
        prev_checkpoint_hash=last.checkpoint_hash if last else GENESIS_HASH,
    )
    cp.checkpoint_hash = checkpoint_hash(cp.prev_checkpoint_hash, cp)
    db.add(cp)
    db.flush()

    if db.get_bind().dialect.name == "postgresql":
        db.execute(
            text("SELECT audit_logs_purge_range(:a, :b)"), {"a": from_seq, "b": through_seq}
        )
    else:
        db.execute(delete(AuditLog).where(AuditLog.seq >= from_seq, AuditLog.seq <= through_seq))
    for row in rows:
        db.expunge(row)
    return cp


# ---------------------------------------------------------------------------
# The job
# ---------------------------------------------------------------------------
def run_retention(
    db: Session,
    *,
    today: date | None = None,
    dry_run: bool = False,
    actor: Any = None,
    delete_object: Callable[[str], None] | None = None,
    put_object: Callable[[str, bytes, str | None], None] | None = None,
) -> dict[str, Any]:
    """One retention pass. Each patient and each audit run commits alone."""
    if delete_object is None or put_object is None:
        from app.core import storage

        delete_object = delete_object or storage.delete_object
        put_object = put_object or storage.put_object
    today = today or _now().date()
    report: dict[str, Any] = {
        "dry_run": dry_run,
        "today": today.isoformat(),
        "patients_due": 0,
        "patients_purged": 0,
        "patients_failed": 0,
        "files_deleted": 0,
        "audit_rows_due": 0,
        "audit_rows_purged": 0,
        "checkpoints": [],
    }

    patients = due_patients(db, today)
    report["patients_due"] = len(patients)
    if not dry_run:
        for patient in patients:
            pid = patient.id
            try:
                counts = hard_purge_patient(db, patient, delete_object=delete_object)
                record_access(
                    db,
                    actor=actor,
                    action=AuditAction.retention_purge,
                    resource_type="patient",
                    resource_id=pid,
                    patient_id=pid,
                    reason="administrative",
                    details={"record_class": "opd_record", "count": counts.get("files", 0)},
                )
                db.commit()
                report["patients_purged"] += 1
                report["files_deleted"] += counts.get("files", 0)
            except Exception:
                db.rollback()
                report["patients_failed"] += 1
                logger.exception("retention purge failed patient id=%s", pid)

    cutoff = _now() - timedelta(days=audit_retention_days())
    runs = _old_runs(db, cutoff)
    report["audit_rows_due"] = sum(b - a + 1 for a, b in runs)
    if not dry_run:
        for from_seq, through_seq in runs:
            try:
                cp = purge_audit_range(db, from_seq, through_seq, put_object=put_object)
                record_access(
                    db,
                    actor=actor,
                    action=AuditAction.audit_purge,
                    resource_type="audit_log",
                    resource_id=cp.id,
                    reason="administrative",
                    details={"from_seq": from_seq, "through_seq": through_seq, "count": cp.row_count},
                )
                db.commit()
                report["audit_rows_purged"] += cp.row_count
                report["checkpoints"].append(
                    {"from_seq": from_seq, "through_seq": through_seq, "rows": cp.row_count}
                )
            except Exception:
                db.rollback()
                logger.exception("audit purge failed range=%s-%s", from_seq, through_seq)
                break
    return report


def checkpoints(db: Session, limit: int = 50) -> list[AuditCheckpoint]:
    return list(
        db.execute(
            select(AuditCheckpoint).order_by(AuditCheckpoint.through_seq.desc()).limit(limit)
        ).scalars()
    )
