"""Summary schemas — the doctor's citation-backed patient snapshot.

Matches the shared API contract:
  Summary  = {id, patient_id, language, generated_at, sections:[Section]}
  Section  = {key, title, items:[SummaryItem]}
  SummaryItem = {text, severity?, trend?, confidence?, verified?,
                 citations:[Citation]}
  Citation = {document_id, label, page?, bbox?, quote?}
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

SectionKey = Literal[
    "complaint",
    "problems",
    "allergies",
    "medications",
    "labs",
    "encounters",
    "flags",
]


class Citation(BaseModel):
    document_id: uuid.UUID
    label: str
    # Where on the document the cited value is (app.rag.citations): 1-based
    # page, normalised [x0, y0, x1, y1] box, and a short verbatim quote.
    page: int | None = None
    bbox: list[float] | None = None
    quote: str | None = Field(default=None, max_length=200)


class SummaryItem(BaseModel):
    text: str
    severity: Literal["high", "med", "low"] | None = None
    trend: Literal["up", "down", "flat"] | None = None
    confidence: float | None = None
    verified: bool | None = None
    citations: list[Citation] = []
    # Clinical-safety grounding (app.safety.grounding). Defaults keep older
    # callers/tests working: an item is assumed grounded unless flagged.
    grounded: bool = True
    grounding_note: str | None = None


class Section(BaseModel):
    key: SectionKey
    title: str
    items: list[SummaryItem] = []


class Grounding(BaseModel):
    """Faithfulness signal for a whole summary (see app.safety.grounding)."""

    score: float = 1.0  # fraction of non-flags items supported by their source
    method: str = "lexical+numeric overlap v1"
    unsupported_count: int = 0
    # Lines removed because they failed the faithfulness check.
    dropped_count: int = 0


class Alert(BaseModel):
    """A neutral, surfacing-only clinical flag — never a diagnosis."""

    level: Literal["critical", "warning", "info"]
    kind: Literal["allergy", "interaction", "abnormal_lab", "missing_data"]
    text: str
    citations: list[Citation] = []


class MissingFact(BaseModel):
    kind: str | None = None
    label: str | None = None
    item_id: str | None = None
    document_id: str | None = None


class Completeness(BaseModel):
    """Hard gate: every verified allergy and high-alert medicine is covered."""

    complete: bool = True
    required_count: int = 0
    missing: list[MissingFact] = []


class SummaryRead(BaseModel):
    id: uuid.UUID
    patient_id: uuid.UUID
    language: str
    generated_at: datetime
    sections: list[Section] = []
    # Clinical-safety additions. Optional with safe defaults so existing
    # callers that don't populate them keep working.
    grounding: Grounding = Grounding()
    alerts: list[Alert] = []
    # Staleness: the documents this summary was generated from, how many
    # extracted items were left out as unverified, and whether the record has
    # changed since (None when not computed, e.g. translated views).
    covered_document_ids: list[uuid.UUID] = []
    unverified_item_count: int = 0
    is_stale: bool | None = None
    # None for summaries generated before the gate existed.
    completeness: Completeness | None = None


class SummaryGenerateResponse(BaseModel):
    status: Literal["generating", "ready"]
    summary_id: uuid.UUID | None = None
