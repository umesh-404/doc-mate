"""Language routes: translated + plain-language views of a patient snapshot.

Both endpoints read the latest *persisted* snapshot (they never generate or
write one) and transform it in the ``app.language`` package.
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
from collections import OrderedDict
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.api._consent import consent_gate
from app.core import ratelimit
from app.core.security import require_action
from app.db.models import AuditAction, ConsentScope
from app.db.session import get_db
from app.governance import audited
from app.language import is_stub_mode, plain_language, stub_note, translate_sections
from app.db.models import Summary
from app.rag.summary import latest_summary
from app.schemas.summary import Section, SummaryItem, SummaryRead

from app.core.scoping import require_patient_access  # platform: facility scope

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


# Derived views are cached in-process per (summary id, language, view). The
# summary row is immutable, so a cached entry never goes stale; nothing is
# written to the database.
_VIEW_CACHE: OrderedDict[tuple, object] = OrderedDict()
_VIEW_CACHE_MAX = 256


def _cached(key: tuple, compute):
    if key in _VIEW_CACHE:
        _VIEW_CACHE.move_to_end(key)
        return copy.deepcopy(_VIEW_CACHE[key])
    value = compute()
    _VIEW_CACHE[key] = copy.deepcopy(value)
    if len(_VIEW_CACHE) > _VIEW_CACHE_MAX:
        _VIEW_CACHE.popitem(last=False)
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
        (summary.id, lang, "translated"), lambda: translate_sections(sections, lang)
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
    text = _cached((summary.id, lang, "plain"), lambda: plain_language(sections, lang))
    return {
        "language": lang,
        "text": text,
        "summary_id": str(summary.id),
        "generated_at": summary.created_at.isoformat() if summary.created_at else None,
    }
