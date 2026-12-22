"""Tamper-evident hash chain over ``audit_logs`` (algorithm v1, frozen).

Each row stores ``prev_hash`` (the previous row's ``row_hash``) and
``row_hash = sha256(prev_hash + "|" + canonical_json(row))``, where the row's
fields are serialised in a fixed, documented form. Editing, deleting or
re-ordering any row breaks every hash after it, which
:func:`verify_chain` detects. Rows are ordered by the gapless ``seq`` column.

Changing :data:`CHAINED_FIELDS` or :func:`canonical` invalidates every
existing chain: add a new algorithm version instead (migration 0004 imports
this module to back-fill legacy rows).
"""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timezone
from typing import Any, Iterable

#: Hash used as ``prev_hash`` for the first row.
GENESIS_HASH = "0" * 64

CHAINED_FIELDS: tuple[str, ...] = (
    "seq",
    "id",
    "created_at",
    "actor_user_id",
    "actor_role",
    "action",
    "resource_type",
    "resource_id",
    "patient_id",
    "break_glass",
    "reason",
    "outcome",
    "request_id",
    "client_ip",
    "user_agent",
    "details",
)


def _norm(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, datetime):
        if value.tzinfo is not None:
            value = value.astimezone(timezone.utc).replace(tzinfo=None)
        return value.isoformat(timespec="microseconds")
    if hasattr(value, "value"):  # enums
        return str(value.value)
    if isinstance(value, dict):
        return {str(k): _norm(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_norm(v) for v in value]
    if isinstance(value, (int, float)):
        return value
    return str(value)


def canonical(row: Any) -> str:
    """Deterministic JSON of the chained fields of ``row`` (object or dict)."""
    get = row.get if isinstance(row, dict) else (lambda k: getattr(row, k, None))
    payload = {field: _norm(get(field)) for field in CHAINED_FIELDS}
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def compute_row_hash(prev_hash: str | None, row: Any) -> str:
    data = f"{prev_hash or GENESIS_HASH}|{canonical(row)}".encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def verify_rows(rows: Iterable[Any]) -> dict[str, Any]:
    """Walk rows in ``seq`` order and report the first break, if any."""
    expected_prev = GENESIS_HASH
    expected_seq: int | None = None
    checked = 0
    for row in rows:
        seq = row.seq if not isinstance(row, dict) else row["seq"]
        prev = row.prev_hash if not isinstance(row, dict) else row["prev_hash"]
        stored = row.row_hash if not isinstance(row, dict) else row["row_hash"]
        if seq is None:
            return _broken(checked, None, "unchained_row")
        if expected_seq is None:
            expected_seq = seq
            if seq != 1:
                return _broken(checked, seq, "chain_does_not_start_at_1")
        if seq != expected_seq:
            return _broken(checked, seq, "sequence_gap")
        if prev != expected_prev:
            return _broken(checked, seq, "prev_hash_mismatch")
        if compute_row_hash(prev, row) != stored:
            return _broken(checked, seq, "row_hash_mismatch")
        checked += 1
        expected_prev = stored
        expected_seq = seq + 1
    return {"ok": True, "checked": checked, "first_bad_seq": None, "problem": None, "head_hash": expected_prev}


def _broken(checked: int, seq: int | None, problem: str) -> dict[str, Any]:
    return {"ok": False, "checked": checked, "first_bad_seq": seq, "problem": problem, "head_hash": None}
