"""Erasure that respects mandatory medical-record retention.

The DPDP Act 2023 s.8(7) and s.12(3) require erasure on request "unless
retention is necessary for the specified purpose or for compliance with any
law". A hospital's OPD record is subject to medical-record retention rules
(IMC Regulations 2002 reg. 1.3.1: three years; state rules, NABH standards
and medico-legal cases can require longer). The conservative behaviour,
documented in docs/COMPLIANCE.md as guidance for the hospital's legal team:

1. **Restrict now.** The patient row is marked restricted. Every clinical
   view answers 404 for it (app/core/scoping.py), it leaves patient lists,
   open queue entries are cancelled and active consent is withdrawn.
2. **Purge derived data now.** Data that only exists to serve care and can be
   rebuilt is deleted at once: retrieval chunks and their embeddings,
   generated summaries with their translations, evaluations and feedback,
   and the OCR text cached on documents. The original documents, reviewed
   clinical items and consult notes are the medical record and are kept.
3. **Hard-purge at the end of retention.** ``retention_until`` is computed
   from the last contact; the retention job (app/governance/retention.py)
   deletes the record and its object-storage files after that date, unless
   a medico-legal ``legal_hold`` is set.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from datetime import date, datetime, timezone
from typing import Any

from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.compliance_models import DataRequest
from app.db.feedback_display_models import SummaryFeedback, SummaryViewCache
from app.db.models import (
    Chunk,
    ClinicalItem,
    Consent,
    ConsentStatus,
    ConsultNote,
    Document,
    Encounter,
    Patient,
    Summary,
    SummaryEval,
    Visit,
)

logger = logging.getLogger("docmate.governance.erasure")

RESTRICTION_ERASURE = "erasure_request"
OPEN_VISIT_STATUSES = ("waiting", "called", "in_consult")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def add_years(day: date, years: int) -> date:
    try:
        return day.replace(year=day.year + years)
    except ValueError:  # 29 February
        return day.replace(year=day.year + years, day=28)


def _as_date(value: Any) -> date | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    return value


def last_contact(db: Session, patient: Patient) -> date:
    """The latest date the hospital dealt with this patient."""
    candidates = [_as_date(patient.created_at) or date.today()]
    for column, where in (
        (Visit.checked_in_at, Visit.patient_id),
        (Encounter.occurred_at, Encounter.patient_id),
        (Document.created_at, Document.patient_id),
        (ConsultNote.created_at, ConsultNote.patient_id),
    ):
        value = db.execute(select(func.max(column)).where(where == patient.id)).scalar()
        if value is not None:
            candidates.append(_as_date(value))
    return max(candidates)


def compute_retention_until(db: Session, patient: Patient) -> date:
    """Last contact plus the longest retention period that applies."""
    years = max(1, int(settings.retention_opd_years))
    has_documents = db.execute(
        select(func.count()).select_from(Document).where(Document.patient_id == patient.id)
    ).scalar_one()
    if has_documents:
        years = max(years, int(settings.retention_document_years))
    return add_years(last_contact(db, patient), years)


def purge_derived(db: Session, patient_id: uuid.UUID) -> dict[str, int]:
    """Delete derived data (embeddings, summaries, caches). Does not commit."""
    summary_ids = list(db.execute(select(Summary.id).where(Summary.patient_id == patient_id)).scalars())
    counts: dict[str, int] = {}
    if summary_ids:
        counts["summary_view_cache"] = db.execute(
            delete(SummaryViewCache).where(SummaryViewCache.summary_id.in_(summary_ids))
        ).rowcount
        counts["summary_evals"] = db.execute(
            delete(SummaryEval).where(SummaryEval.summary_id.in_(summary_ids))
        ).rowcount
        counts["summary_feedback"] = db.execute(
            delete(SummaryFeedback).where(SummaryFeedback.summary_id.in_(summary_ids))
        ).rowcount
    counts["summaries"] = db.execute(delete(Summary).where(Summary.patient_id == patient_id)).rowcount
    counts["chunks"] = db.execute(delete(Chunk).where(Chunk.patient_id == patient_id)).rowcount
    counts["ocr_text"] = db.execute(
        update(Document)
        .where(Document.patient_id == patient_id, Document.extracted_text.is_not(None))
        .values(extracted_text=None)
    ).rowcount
    return {k: int(v or 0) for k, v in counts.items()}


def restrict_patient(
    db: Session,
    patient: Patient,
    *,
    legal_hold: bool = False,
    actor: Any = None,
) -> dict[str, Any]:
    """Soft-erase: restrict, purge derived data, schedule the hard purge.

    Idempotent. Does not commit; the caller commits with its audit row.
    """
    now = _now()
    if patient.restricted_at is None:
        patient.restricted_at = now
        patient.restriction_reason = RESTRICTION_ERASURE
    patient.retention_until = compute_retention_until(db, patient)
    patient.legal_hold = bool(legal_hold or patient.legal_hold)

    cancelled = db.execute(
        update(Visit)
        .where(Visit.patient_id == patient.id, Visit.status.in_(OPEN_VISIT_STATUSES))
        .values(status="cancelled", cancelled_at=now, cancel_reason="data_erasure")
    ).rowcount
    withdrawn = db.execute(
        update(Consent)
        .where(Consent.patient_id == patient.id, Consent.status == ConsentStatus.granted)
        .values(status=ConsentStatus.revoked, revoked_at=now, withdrawal_channel="other")
    ).rowcount
    derived = purge_derived(db, patient.id)
    db.flush()
    return {
        "retention_until": patient.retention_until,
        "legal_hold": patient.legal_hold,
        "visits_cancelled": int(cancelled or 0),
        "consents_withdrawn": int(withdrawn or 0),
        "derived_purged": derived,
    }


def storage_keys(db: Session, patient_id: uuid.UUID) -> list[str]:
    keys = list(
        db.execute(
            select(Document.storage_key).where(
                Document.patient_id == patient_id, Document.storage_key.is_not(None)
            )
        ).scalars()
    )
    keys += list(
        db.execute(
            select(ConsultNote.audio_key).where(
                ConsultNote.patient_id == patient_id, ConsultNote.audio_key.is_not(None)
            )
        ).scalars()
    )
    return keys


def hard_purge_patient(
    db: Session,
    patient: Patient,
    *,
    delete_object: Callable[[str], None],
) -> dict[str, int]:
    """Delete a patient's record and files for good. Does not commit.

    Object-storage files go first: if one cannot be deleted the exception
    propagates, the caller rolls back and the next run tries again, so the
    database never forgets a file that still exists.
    """
    pid = patient.id
    keys = storage_keys(db, pid)
    for key in keys:
        delete_object(key)

    counts = purge_derived(db, pid)
    counts["clinical_items"] = db.execute(delete(ClinicalItem).where(ClinicalItem.patient_id == pid)).rowcount
    counts["documents"] = db.execute(delete(Document).where(Document.patient_id == pid)).rowcount
    counts["consult_notes"] = db.execute(delete(ConsultNote).where(ConsultNote.patient_id == pid)).rowcount
    counts["visits"] = db.execute(delete(Visit).where(Visit.patient_id == pid)).rowcount
    counts["encounters"] = db.execute(delete(Encounter).where(Encounter.patient_id == pid)).rowcount
    counts["consents"] = db.execute(delete(Consent).where(Consent.patient_id == pid)).rowcount
    # Requests stay as evidence that the erasure happened, without the
    # requester's identity (patient_ref is an opaque id).
    db.execute(
        update(DataRequest)
        .where(DataRequest.patient_id == pid)
        .values(patient_id=None, requester_name=None, requester_contact=None, details=None, payload=None)
    )
    db.expunge(patient)
    db.execute(delete(Patient).where(Patient.id == pid))
    db.flush()
    counts["files"] = len(keys)
    logger.info("hard-purged patient id=%s files=%d", pid, len(keys))
    return {k: int(v or 0) for k, v in counts.items()}
