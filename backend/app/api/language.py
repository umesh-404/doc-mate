"""Language routes: translated + plain-language views of a patient snapshot.

Both endpoints read the latest *persisted* snapshot (they never generate or
write one) and transform it in the ``app.language`` package. The rendering is
cached in ``summary_view_cache`` (see the note below).
Translation preserves all clinical values, numbers, doses, drug names, and
citations (PROJECT.md section 4); plain-language output simplifies jargon while
still stating no diagnosis. Offline-by-default (glossary/template stubs); real
mode is routed through ``app.llm``.

Contract v2:
  GET /patients/{id}/summary/translated?lang=en|hi|ta|te -> SummaryRead (translated)
  GET /patients/{id}/summary/plain?lang=en|hi|ta|te      -> {language, text}
"""

from __future__ import annotations

import copy
import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.api._consent import consent_gate
from app.core import ratelimit
from app.core.scoping import require_patient_access  # platform: facility scope
from app.core.security import require_action
from app.db.feedback_display_models import SummaryViewCache
from app.db.models import AuditAction, ConsentScope, Summary
from app.db.session import get_db
from app.governance import audited
from app.language import is_stub_mode, plain_language, stub_note, translate_sections
from app.rag.summary import latest_summary
from app.schemas.summary import Section, SummaryItem, SummaryRead

router = APIRouter(prefix="/patients", tags=["language"])

Lang = Literal["en", "hi", "ta", "te"]


def _load_summary(db: Session, patient_id: uuid.UUID) -> Summary:
    """Return the latest persisted snapshot to translate. Never generates.

    GET routes must not write (generating here used to persist a new English
    summary on every view and replace the doctor's latest one). The English
    summary is the preferred source text; otherwise the newest in any language.
    """
    summary = latest_summary(db, patient_id, "en") or latest_summary(db, patient_id)
    if summary is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "summary_not_found", "message": "No summary yet"},
        )
    return summary


# Derived views are cached in the ``summary_view_cache`` table, keyed by
# (summary id, language, mode), so every API worker and replica shares them.
# A summary row is immutable, so an entry never goes stale; rows go away with
# their summary (ON DELETE CASCADE). An entry computed in stub mode is not
# served once a real provider is configured (and vice versa): it is recomputed
# and replaced.
#
# NOTE: this is the one write these GET routes make. They still never write a
# *summary*; they only store a rendering of an existing one. The cache row is
# committed together with the route's audit row (audited() commits once at
# the end); a concurrent write of the same key is an upsert, not an error.


def _upsert_cache(db: Session, key: tuple[uuid.UUID, str, str], payload: dict) -> None:
    summary_id, language, mode = key
    dialect = db.get_bind().dialect.name
    if dialect == "postgresql":
        from sqlalchemy.dialects.postgresql import insert
    else:
        from sqlalchemy.dialects.sqlite import insert
    stmt = insert(SummaryViewCache).values(
        summary_id=summary_id, language=language, mode=mode, payload=payload
    )
    stmt = stmt.on_conflict_do_update(
        index_elements=[
            SummaryViewCache.summary_id,
            SummaryViewCache.language,
            SummaryViewCache.mode,
        ],
        set_={"payload": stmt.excluded.payload},
    )
    db.execute(stmt)


def _cached(db: Session, key: tuple[uuid.UUID, str, str], compute):
    """Return the cached rendering for ``key``, computing and storing it on a
    miss. The returned value is a fresh copy the caller may mutate."""
    stub = bool(is_stub_mode())
    row = db.get(SummaryViewCache, key)
    if row is not None and isinstance(row.payload, dict) and row.payload.get("stub") == stub:
        return copy.deepcopy(row.payload.get("value"))
    value = compute()
    _upsert_cache(db, key, {"stub": stub, "value": copy.deepcopy(value)})
    return value


@router.get(
    "/{patient_id}/summary/translated",
    response_model=SummaryRead,
    dependencies=[
        require_action("summary.translate"),
        Depends(require_patient_access()),  # facility scope
        ratelimit.rate_limit("llm", "rate_limit_llm", per="user"),
        Depends(consent_gate(AuditAction.view_summary, scope=ConsentScope.summary_only)),
        audited(AuditAction.view_summary, resource_type="summary_translation"),
    ],
)
def get_translated_summary(
    patient_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    lang: Annotated[Lang, Query()] = "en",
) -> SummaryRead:
    """Return the patient snapshot with titles + item text translated to ``lang``.

    Numbers, doses, drug names, and citations are unchanged. In stub mode a
    low-severity note is appended to the ``flags`` section so callers know the
    translation is glossary-based and that full MT needs real mode.
    """
    summary = _load_summary(db, patient_id)
    sections = copy.deepcopy(list(summary.sections or []))
    translated = _cached(
        db, (summary.id, lang, "translated"), lambda: translate_sections(sections, lang)
    )

    if lang != "en" and is_stub_mode():
        note = stub_note(lang)
        if note:
            for section in translated:
                if section.get("key") == "flags":
                    section["items"].append(
                        {"text": note, "severity": "low", "citations": []}
                    )
                    break

    meta = summary.generation_metadata or {}
    return SummaryRead(
        id=summary.id,
        patient_id=patient_id,
        language=lang,
        generated_at=summary.created_at,
        covered_document_ids=meta.get("covered_document_ids") or [],
        unverified_item_count=int(meta.get("unverified_item_count") or 0),
        alerts=meta.get("alerts") or [],
        grounding=meta.get("grounding") or {},
        sections=[
            Section(
                key=s["key"],
                title=s["title"],
                items=[SummaryItem(**it) for it in s.get("items", [])],
            )
            for s in translated
        ],
    )


@router.get(
    "/{patient_id}/summary/plain",
    dependencies=[
        require_action("summary.translate"),
        Depends(require_patient_access()),  # facility scope
        ratelimit.rate_limit("llm", "rate_limit_llm", per="user"),
        Depends(consent_gate(AuditAction.view_summary, scope=ConsentScope.summary_only)),
        audited(AuditAction.view_summary, resource_type="summary_plain"),
    ],
)
def get_plain_summary(
    patient_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    lang: Annotated[Lang, Query()] = "en",
) -> dict:
    """Return a short, patient-friendly plain-language narrative in ``lang``."""
    summary = _load_summary(db, patient_id)
    sections = copy.deepcopy(list(summary.sections or []))
    text = _cached(db, (summary.id, lang, "plain"), lambda: plain_language(sections, lang))
    return {
        "language": lang,
        "text": text,
        "summary_id": str(summary.id),
        "generated_at": summary.created_at.isoformat() if summary.created_at else None,
    }
