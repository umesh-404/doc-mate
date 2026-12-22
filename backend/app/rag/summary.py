"""Citation-grounded summary generation + persistence.

Assembles a patient's context, calls the LLM layer to produce structured
sections, enforces the citation rule (every non-flag item must cite a real
source document), and persists a :class:`Summary` row (PROJECT.md section 6b).
"""

from __future__ import annotations

import hashlib
import logging
import uuid
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import ClinicalItem, Document, DocumentStatus, Patient, Summary
from app.llm import service as llm
from app.rag.citations import attach_locations, item_locations
from app.rag.retrieval import (
    gather_context,
    narrative_context,
    retrieve_narrative,
)
from app.safety.alerts import build_alerts
from app.safety.faithfulness import check_faithfulness, completeness_gate, incomplete_flag
from app.schemas.summary import SummaryRead

logger = logging.getLogger("docmate.rag")


def _enforce_citations(sections: list[dict], allowed_ids: set[str]) -> list[dict]:
    """Drop non-flag summary items lacking a resolvable source citation."""
    cleaned: list[dict] = []
    for section in sections:
        key = section.get("key")
        kept = []
        for item in section.get("items", []):
            cites = [
                c
                for c in (item.get("citations") or [])
                if str(c.get("document_id")) in allowed_ids
            ]
            if not cites and key != "flags":
                continue
            item["citations"] = cites
            kept.append(item)
        section = {**section, "items": kept}
        cleaned.append(section)
    return cleaned


# ---------------------------------------------------------------------------
# Verification gate (enforced here, not left to the prompt)
# ---------------------------------------------------------------------------
def _partition_context(context: list[dict]) -> tuple[list[dict], list[dict]]:
    """Split facts into (verified, pending). Rejected items never get here."""
    verified = [c for c in context if c.get("verified")]
    pending = [c for c in context if not c.get("verified")]
    return verified, pending


def _reviewed_document_ids(db: Session, patient_id: uuid.UUID) -> set[str]:
    """Documents a human has signed off (status verified)."""
    rows = db.execute(
        select(Document.id).where(
            Document.patient_id == patient_id,
            Document.status == DocumentStatus.verified,
        )
    ).all()
    return {str(r[0]) for r in rows}


def record_state(db: Session, patient_id: uuid.UUID, awaiting_verification: int) -> dict:
    """Counts that explain an empty summary: documents by processing state,
    and extracted items still awaiting verification."""
    statuses = [
        getattr(st, "value", st)
        for (st,) in db.execute(
            select(Document.status).where(Document.patient_id == patient_id)
        ).all()
    ]
    return {
        "documents": len(statuses),
        "unprocessed_documents": sum(1 for st in statuses if st in ("uploaded", "processing")),
        "failed_documents": sum(1 for st in statuses if st == "failed"),
        "awaiting_verification": awaiting_verification,
    }


def _pending_flags(pending: list[dict]) -> list[dict]:
    """One flag per source document with unverified extractions.

    The flag names only counts and kinds, never the unverified values, so an
    unconfirmed dose or allergy cannot be read as fact from the summary.
    """
    by_doc: dict[str, list[dict]] = {}
    for fact in pending:
        by_doc.setdefault(fact["document_id"], []).append(fact)
    flags: list[dict] = []
    for doc_id, facts in by_doc.items():
        kinds: dict[str, int] = {}
        for f in facts:
            kinds[f["kind"]] = kinds.get(f["kind"], 0) + 1
        parts = ", ".join(f"{n} {k}{'s' if n > 1 else ''}" for k, n in sorted(kinds.items()))
        label = facts[0].get("citation_label") or "Source"
        flags.append(
            {
                "text": f"{len(facts)} extracted item(s) from {label} await verification "
                f"({parts}); not included in this summary.",
                "severity": "high" if "allergy" in kinds or "medication" in kinds else "med",
                "verified": False,
                "citations": [{"document_id": doc_id, "label": label}],
            }
        )
    return flags


def _mark_verified(sections: list[dict]) -> list[dict]:
    """Every non-flag line was generated from verified facts only."""
    for section in sections:
        if section.get("key") == "flags":
            continue
        for item in section.get("items", []):
            item["verified"] = True
    return sections


def _fingerprint(db: Session, patient_id: uuid.UUID) -> str:
    """Hash of everything a summary depends on: the patient's documents (id,
    status) and clinical items (id, review state, values). Any upload,
    extraction, verification, edit or rejection changes it."""
    docs = db.execute(
        select(Document.id, Document.status).where(Document.patient_id == patient_id)
    ).all()
    items = db.execute(
        select(
            ClinicalItem.id,
            ClinicalItem.review_status,
            ClinicalItem.label,
            ClinicalItem.value,
            ClinicalItem.unit,
            ClinicalItem.effective_date,
        ).where(ClinicalItem.patient_id == patient_id)
    ).all()
    parts = sorted(f"d:{d}:{getattr(st, 'value', st)}" for d, st in docs)
    parts += sorted("i:" + "\x1f".join(str(v) for v in row) for row in items)
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()


def latest_summary(
    db: Session, patient_id: uuid.UUID, language: str | None = None
) -> Summary | None:
    stmt = select(Summary).where(Summary.patient_id == patient_id)
    if language:
        stmt = stmt.where(Summary.language == language)
    stmt = stmt.order_by(Summary.created_at.desc(), Summary.id.desc()).limit(1)
    return db.execute(stmt).scalars().first()


def summary_is_stale(db: Session, patient_id: uuid.UUID, summary: Summary | None = None) -> bool:
    """True when there is no summary, or its inputs have changed since."""
    summary = summary or latest_summary(db, patient_id)
    if summary is None:
        return True
    stored = (summary.generation_metadata or {}).get("input_fingerprint")
    return stored is None or stored != _fingerprint(db, patient_id)


def generate_patient_summary(
    db: Session,
    patient_id: uuid.UUID,
    language: str | None = None,
) -> Summary | None:
    """Generate and persist a patient snapshot. Returns None if patient missing.

    Only verified clinical items reach generation, safety alerts and the
    citable set. Unverified extractions appear solely as "awaiting
    verification" flags without their values. Narrative prose is taken only
    from documents a human has signed off.
    """
    patient = db.get(Patient, patient_id)
    if patient is None:
        logger.warning("summary skipped: patient id=%s not found", patient_id)
        return None

    language = language or patient.preferred_language or "en"
    fingerprint = _fingerprint(db, patient_id)
    # Hybrid retrieval (see app/rag/retrieval.py): the exhaustive structured
    # facts remain the backbone, plus semantically retrieved narrative prose
    # from the pgvector chunk index for the story the structured items miss.
    context_all = gather_context(db, patient_id)
    context, pending = _partition_context(context_all)
    reviewed_docs = _reviewed_document_ids(db, patient_id)
    narrative_hits = [
        h
        for h in retrieve_narrative(db, patient_id, context=context)
        if str(h.get("document_id")) in reviewed_docs
    ]
    narrative = narrative_context(narrative_hits)
    # Narrative chunks always cite a real document of this patient, so they
    # widen the citable set without weakening the "no citation, no line" rule.
    allowed_ids = {c["document_id"] for c in context}
    allowed_ids |= {n["document_id"] for n in narrative if n.get("document_id")}

    patient_view = {
        "full_name": patient.full_name,
        "age": patient.age,
        "sex": patient.sex,
        "preferred_language": language,
    }

    sections = llm.generate_summary(patient_view, context + narrative)
    sections = _enforce_citations(sections, allowed_ids)
    sections = _mark_verified(sections)
    # Page, box and quote for each citation, from the cited items' extraction
    # data (or the model's own, validated against the source).
    sections = attach_locations(sections, context + narrative, item_locations(db, context))
    pending_flags = _pending_flags(pending)
    if pending_flags:
        flags = next((s for s in sections if s.get("key") == "flags"), None)
        if flags is None:
            flags = {"key": "flags", "title": "Flags", "items": []}
            sections.append(flags)
        flags["items"] = pending_flags + list(flags.get("items", []))

    # Clinical-safety pass (PROJECT.md section 4): grade each generated line's
    # grounding against its cited source, then assemble neutral surfacing
    # alerts (allergies, interactions, out-of-range labs, missing data). Both
    # are deterministic and run identically in stub mode (no LLM/network).
    # Grounding is graded against structured facts *and* retrieved prose, so a
    # line quoting a discharge summary verifies against the source words.
    sections, grounding = check_faithfulness(
        sections, context + narrative, summary_ref=f"patient:{patient_id}"
    )
    # Completeness gate: every verified allergy and high-alert medicine must
    # be in the summary, or it is marked incomplete with a flag naming them.
    completeness = completeness_gate(sections, context)
    gate_flag = incomplete_flag(completeness, context)
    if gate_flag is not None:
        flags = next((s for s in sections if s.get("key") == "flags"), None)
        if flags is None:
            flags = {"key": "flags", "title": "Flags", "items": []}
            sections.append(flags)
        flags["items"] = [gate_flag] + list(flags.get("items", []))
    # Alerts are computed from verified structured facts only — narrative
    # prose and unconfirmed extractions must never drive a safety alert.
    alerts = build_alerts(context, record_state(db, patient_id, len(pending)))
    pending_allergies = sum(1 for p in pending if p.get("kind") == "allergy")
    if pending_allergies:
        alerts.insert(
            0,
            {
                "level": "warning",
                "kind": "missing_data",
                "text": f"{pending_allergies} allergy record(s) extracted but not yet "
                "verified. Confirm allergies before prescribing.",
                "citations": [
                    {"document_id": p["document_id"], "label": p.get("citation_label") or "Source"}
                    for p in pending
                    if p.get("kind") == "allergy"
                ][:3],
            },
        )

    covered = sorted(allowed_ids)
    generated_at = datetime.now(timezone.utc)
    summary = Summary(
        # Explicit (microsecond) timestamp so "latest summary" is unambiguous
        # even for two generations within one second.
        created_at=generated_at,
        patient_id=patient_id,
        encounter_id=None,
        language=language,
        sections=sections,
        generation_metadata={
            "mode": "stub" if llm.is_stub_mode() else "provider",
            "fact_count": len(context),
            "unverified_item_count": len(pending),
            # Staleness inputs: which documents fed this summary and a hash of
            # the record state it was generated from.
            "covered_document_ids": covered,
            "input_fingerprint": fingerprint,
            "generated_at": generated_at.isoformat(),
            # Hybrid retrieval provenance (ids/counts only, no patient text).
            "retrieval": {
                "structured_facts": len(context),
                "narrative_chunks": len(narrative),
                "mode": "exhaustive+narrative",
                "verified_only": True,
            },
            # Persisted inside the existing JSON payload — no new DB columns.
            "grounding": grounding,
            "completeness": completeness,
            "alerts": alerts,
        },
    )
    db.add(summary)
    db.commit()
    db.refresh(summary)
    logger.info(
        "generated summary id=%s patient id=%s facts=%d pending=%d chunks=%d "
        "grounding=%.2f alerts=%d",
        summary.id,
        patient_id,
        len(context),
        len(pending),
        len(narrative),
        grounding["score"],
        len(alerts),
    )
    return summary


def build_summary_read(summary: Summary, db: Session | None = None) -> SummaryRead:
    """Build the API ``SummaryRead`` for a persisted summary, including the
    clinical-safety grounding + alerts stashed in ``generation_metadata``.

    With ``db`` the response also says whether the summary is stale (the
    record changed since it was generated).
    Falls back to safe defaults for summaries generated before the safety pass.
    """
    meta = summary.generation_metadata or {}
    return SummaryRead(
        id=summary.id,
        patient_id=summary.patient_id,
        language=summary.language,
        generated_at=summary.created_at,
        sections=summary.sections or [],
        grounding=meta.get("grounding") or {},
        alerts=meta.get("alerts") or [],
        covered_document_ids=meta.get("covered_document_ids") or [],
        unverified_item_count=int(meta.get("unverified_item_count") or 0),
        completeness=meta.get("completeness"),
        is_stale=summary_is_stale(db, summary.patient_id, summary) if db is not None else None,
    )
