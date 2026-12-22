"""Summary feedback: doctors flag what a summary got wrong, missed or made
unclear (or found helpful); admins see the aggregate.

    POST /summaries/{summary_id}/feedback   (doctor)
    GET  /admin/feedback?since=&facility_id= (admin)

The admin view is quality oversight, not clinical access: counts by kind and
by section plus the latest 50 rows as ids and codes. It never includes patient
names or ids, and never the free-text note, which may carry clinical content.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import api_error
from app.core.scoping import require_patient_access
from app.core.security import CurrentUser, require_action
from app.db.feedback_display_models import FEEDBACK_KINDS, SummaryFeedback
from app.db.models import AuditAction, Patient, Summary
from app.db.session import get_db
from app.governance import audited, record_access
from app.schemas.clinical import (
    FeedbackCreate,
    FeedbackCreated,
    FeedbackEntry,
    FeedbackKindCounts,
    FeedbackReport,
    FeedbackSectionCounts,
)

router = APIRouter(tags=["feedback"])

#: Rows listed individually in the admin report.
LATEST_LIMIT = 50
#: Default reporting window when ``since`` is omitted.
DEFAULT_WINDOW = timedelta(days=30)


def _sections(summary: Summary) -> dict[str, list]:
    out: dict[str, list] = {}
    for section in summary.sections or []:
        if isinstance(section, dict) and isinstance(section.get("key"), str):
            items = section.get("items")
            out[section["key"]] = items if isinstance(items, list) else []
    return out


@router.post(
    "/summaries/{summary_id}/feedback",
    response_model=FeedbackCreated,
    status_code=status.HTTP_201_CREATED,
    dependencies=[
        require_action("summary.feedback"),
        Depends(require_patient_access(via_model=Summary, via_param="summary_id")),  # facility scope
        audited(
            AuditAction.summary_feedback,
            resource_type="summary",
            resource_param="summary_id",
        ),
    ],
)
def create_feedback(
    request: Request,
    summary_id: uuid.UUID,
    payload: FeedbackCreate,
    db: Annotated[Session, Depends(get_db)],
    user: CurrentUser,
) -> FeedbackCreated:
    summary = db.get(Summary, summary_id)
    if summary is None:
        raise api_error(status.HTTP_404_NOT_FOUND, "summary_not_found", "Summary not found")
    request.state.audit_patient_id = summary.patient_id

    sections = _sections(summary)
    if payload.section_key not in sections:
        raise api_error(
            422,
            "unknown_section",
            "This summary has no such section",
        )
    if payload.item_index is not None and payload.item_index >= len(sections[payload.section_key]):
        raise api_error(
            422,
            "unknown_item",
            "This section has no item at that index",
        )

    patient = db.get(Patient, summary.patient_id)
    feedback = SummaryFeedback(
        summary_id=summary.id,
        patient_id=summary.patient_id,
        facility_id=getattr(patient, "facility_id", None),
        author_user_id=user.id,
        section_key=payload.section_key,
        item_index=payload.item_index,
        kind=payload.kind,
        note=payload.note,
    )
    db.add(feedback)
    db.flush()
    record_access(
        db,
        actor=user,
        action=AuditAction.summary_feedback,
        resource_type="summary",
        resource_id=summary.id,
        patient_id=summary.patient_id,
        outcome=201,
        details={"kind": payload.kind},
    )
    db.commit()
    db.refresh(feedback)
    return FeedbackCreated(id=feedback.id, created_at=feedback.created_at)


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


@router.get(
    "/admin/feedback",
    response_model=FeedbackReport,
    dependencies=[
        require_action("feedback.read"),
        audited(AuditAction.view_feedback, resource_type="feedback_report"),
    ],
)
def feedback_report(
    db: Annotated[Session, Depends(get_db)],
    since: Annotated[datetime | None, Query()] = None,
    facility_id: Annotated[uuid.UUID | None, Query()] = None,
) -> FeedbackReport:
    """Counts by kind and by section since ``since`` (default: 30 days ago),
    plus the latest 50 rows without patient identity or notes."""
    start = _aware(since) if since else datetime.now(timezone.utc) - DEFAULT_WINDOW
    conditions = [SummaryFeedback.created_at >= start]
    if facility_id is not None:
        conditions.append(SummaryFeedback.facility_id == facility_id)

    rows = db.execute(
        select(SummaryFeedback.section_key, SummaryFeedback.kind, func.count())
        .where(*conditions)
        .group_by(SummaryFeedback.section_key, SummaryFeedback.kind)
    ).all()
    by_kind = {k: 0 for k in FEEDBACK_KINDS}
    sections: dict[str, dict[str, int]] = {}
    for section_key, kind, count in rows:
        if kind not in by_kind:
            continue
        by_kind[kind] += int(count)
        sections.setdefault(section_key, {k: 0 for k in FEEDBACK_KINDS})[kind] += int(count)

    latest = db.execute(
        select(SummaryFeedback)
        .where(*conditions)
        .order_by(SummaryFeedback.created_at.desc(), SummaryFeedback.id)
        .limit(LATEST_LIMIT)
    ).scalars()
    return FeedbackReport(
        since=start,
        facility_id=facility_id,
        total=sum(by_kind.values()),
        by_kind=FeedbackKindCounts(**by_kind),
        by_section=[
            FeedbackSectionCounts(
                section_key=key, total=sum(counts.values()), by_kind=FeedbackKindCounts(**counts)
            )
            for key, counts in sorted(sections.items(), key=lambda kv: (-sum(kv[1].values()), kv[0]))
        ],
        latest=[
            FeedbackEntry(
                id=f.id,
                created_at=f.created_at,
                summary_id=f.summary_id,
                facility_id=f.facility_id,
                section_key=f.section_key,
                item_index=f.item_index,
                kind=f.kind,
                has_note=bool(f.note),
            )
            for f in latest
        ],
    )
