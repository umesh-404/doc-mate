"""Human review of extracted clinical items, with provenance.

``verified`` stays the boolean the rest of the code reads; it is True exactly
when ``review_status`` is ``verified`` or ``edited``. Every review action
records who did it and when. Edits keep the machine-extracted values in
``original_values`` and never change ``extraction_key``, so re-ingesting the
document matches the edited row instead of re-adding the original.
"""

from __future__ import annotations

from datetime import date, datetime, timezone

from app.db.models import ClinicalItem, ReviewStatus, User

EDITABLE_FIELDS = ("label", "value", "unit", "effective_date")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def mark_item_verified(item: ClinicalItem, user: User) -> None:
    """Accept an extraction as correct. Rejected items stay rejected (reset
    them first); edited items keep their edit provenance."""
    if item.review_status == ReviewStatus.rejected.value:
        return
    if item.review_status == ReviewStatus.edited.value and item.verified:
        return  # an edit already counts as verified; keep its provenance
    item.verified = True
    item.review_status = ReviewStatus.verified.value
    item.verified_by_user_id = user.id
    item.verified_at = _now()


def edit_item(item: ClinicalItem, user: User, changes: dict, reason: str | None) -> None:
    """Correct an extraction. The corrected item counts as verified."""
    if item.original_values is None:
        item.original_values = {
            "label": item.label,
            "value": item.value,
            "unit": item.unit,
            "date": item.effective_date.isoformat() if item.effective_date else None,
        }
    for key in EDITABLE_FIELDS:
        if key in changes:
            value = changes[key]
            if key == "effective_date" and isinstance(value, str):
                value = date.fromisoformat(value)
            setattr(item, key, value)
    item.verified = True
    item.review_status = ReviewStatus.edited.value
    item.review_reason = reason
    item.verified_by_user_id = user.id
    item.verified_at = _now()


def reject_item(item: ClinicalItem, user: User, reason: str) -> None:
    """Mark an extraction as wrong. Rejected items never reach a summary."""
    item.verified = False
    item.review_status = ReviewStatus.rejected.value
    item.review_reason = reason
    item.verified_by_user_id = user.id
    item.verified_at = _now()


def reset_item(item: ClinicalItem) -> None:
    """Back to pending (e.g. a verifier undoing a mistaken accept)."""
    item.verified = False
    item.review_status = ReviewStatus.pending.value
    item.review_reason = None
    item.verified_by_user_id = None
    item.verified_at = None
