"""Schemas for observations, summary feedback and waiting-room display tokens."""

from __future__ import annotations

import math
import uuid
from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

FlagLiteral = Literal["H", "L", "N", "A"]
FeedbackKind = Literal["wrong", "missing", "unclear", "helpful"]


# ---------------------------------------------------------------------------
# Observations (ClinicalItem kind=observation, keys from ClinicalItem.data)
# ---------------------------------------------------------------------------
class ReferenceRange(BaseModel):
    low: float | None = None
    high: float | None = None
    text: str | None = None
    # "report": printed on the document. "typical": from the lab-defaults
    # table; the UI must label it as such.
    source: Literal["report", "typical"] | None = None


class Citation(BaseModel):
    page: int | None = None
    # [x0, y0, x1, y1], normalised 0..1.
    bbox: list[float] | None = None
    quote: str | None = None


class ObservationRead(BaseModel):
    id: uuid.UUID
    label: str
    value: str | None = None
    value_num: float | None = None
    unit: str | None = None
    effective_date: date | None = None
    reference_range: ReferenceRange | None = None
    flag: FlagLiteral | None = None
    verified: bool
    review_status: str
    confidence: float | None = None
    source_document_id: uuid.UUID
    citation: Citation | None = None


def parse_number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    out = float(value)
    return out if math.isfinite(out) else None


def _text(value: Any, limit: int) -> str | None:
    if not isinstance(value, str):
        return None
    value = value.strip()
    return value[:limit] or None


def parse_reference_range(raw: Any) -> ReferenceRange | None:
    """Tolerant reader: wrong shapes become ``None``, never an error."""
    if not isinstance(raw, dict):
        return None
    source = raw.get("source")
    rr = ReferenceRange(
        low=parse_number(raw.get("low")),
        high=parse_number(raw.get("high")),
        text=_text(raw.get("text"), 120),
        source=source if source in ("report", "typical") else None,
    )
    if rr.low is None and rr.high is None and rr.text is None:
        return None
    return rr


def parse_citation(raw: Any) -> Citation | None:
    if not isinstance(raw, dict):
        return None
    page = raw.get("page")
    bbox = raw.get("bbox")
    nums = [parse_number(v) for v in bbox] if isinstance(bbox, list) else []
    citation = Citation(
        page=page if isinstance(page, int) and not isinstance(page, bool) and page >= 0 else None,
        bbox=(
            [min(1.0, max(0.0, v)) for v in nums]  # type: ignore[type-var]
            if len(nums) == 4 and all(v is not None for v in nums)
            else None
        ),
        quote=_text(raw.get("quote"), 200),
    )
    if citation.page is None and citation.bbox is None and citation.quote is None:
        return None
    return citation


def parse_flag(raw: Any) -> FlagLiteral | None:
    return raw if raw in ("H", "L", "N", "A") else None


# ---------------------------------------------------------------------------
# Summary feedback
# ---------------------------------------------------------------------------
class FeedbackCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    section_key: str = Field(min_length=1, max_length=64, pattern=r"^[a-z0-9_]+$")
    item_index: int | None = Field(default=None, ge=0, le=999)
    kind: FeedbackKind
    note: str | None = Field(default=None, max_length=500)

    @field_validator("note")
    @classmethod
    def _blank_note_is_none(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        return value or None


class FeedbackCreated(BaseModel):
    id: uuid.UUID
    created_at: datetime


class FeedbackKindCounts(BaseModel):
    wrong: int = 0
    missing: int = 0
    unclear: int = 0
    helpful: int = 0


class FeedbackSectionCounts(BaseModel):
    section_key: str
    total: int
    by_kind: FeedbackKindCounts


class FeedbackEntry(BaseModel):
    """One feedback row as an admin sees it: codes and ids, no patient
    identity and no free text (the note may carry clinical content)."""

    id: uuid.UUID
    created_at: datetime
    summary_id: uuid.UUID
    facility_id: uuid.UUID | None = None
    section_key: str
    item_index: int | None = None
    kind: FeedbackKind
    has_note: bool


class FeedbackReport(BaseModel):
    since: datetime
    facility_id: uuid.UUID | None = None
    total: int
    by_kind: FeedbackKindCounts
    by_section: list[FeedbackSectionCounts]
    latest: list[FeedbackEntry]


# ---------------------------------------------------------------------------
# Waiting-room display tokens
# ---------------------------------------------------------------------------
class DisplayTokenCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: str | None = Field(default=None, max_length=64)
    expires_in_days: int = Field(default=30, ge=1, le=365)


class DisplayTokenCreated(BaseModel):
    id: uuid.UUID
    token: str
    url_path: str
    expires_at: datetime
    label: str | None = None


class DisplayTokenRead(BaseModel):
    id: uuid.UUID
    department_id: uuid.UUID
    label: str | None = None
    created_at: datetime
    expires_at: datetime
    revoked_at: datetime | None = None
    active: bool


class DisplayDepartment(BaseModel):
    name: str


class PublicDisplay(BaseModel):
    """Public waiting-room board. Token labels only: no names, no scores."""

    department: DisplayDepartment
    now_serving: list[str]
    next: list[str]
    updated_at: datetime
