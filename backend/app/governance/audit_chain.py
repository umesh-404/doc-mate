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


def _get(row: Any, key: str) -> Any:
    return row[key] if isinstance(row, dict) else getattr(row, key, None)


def verify_rows(rows: Iterable[Any], checkpoints: Iterable[Any] | None = None) -> dict[str, Any]:
    """Walk rows in ``seq`` order and report the first break, if any.

    ``checkpoints`` (``audit_checkpoints`` rows) bridge ranges that retention
    purged: a gap from the expected ``seq`` is accepted only when a run of
    checkpoints starts exactly there, its ``anchor_before`` equals the hash
    the chain had reached, and its ``anchor_after`` is what the next live row
    carries as ``prev_hash``. Hashing is unchanged (algorithm v1).
    """
    by_from = {int(_get(cp, "from_seq")): cp for cp in (checkpoints or ())}
    expected_prev = GENESIS_HASH
    expected_seq = 1
    checked = 0
    bridged = 0
    for row in rows:
        seq = _get(row, "seq")
        prev = _get(row, "prev_hash")
        stored = _get(row, "row_hash")
        if seq is None:
            return _broken(checked, None, "unchained_row")
        while seq > expected_seq:
            cp = by_from.get(expected_seq)
            if cp is None:
                problem = "chain_does_not_start_at_1" if checked == 0 and not bridged else "sequence_gap"
                return _broken(checked, seq, problem)
            if _get(cp, "anchor_before") != expected_prev:
                return _broken(checked, seq, "checkpoint_anchor_mismatch")
            expected_prev = _get(cp, "anchor_after")
            expected_seq = int(_get(cp, "through_seq")) + 1
            bridged += 1
        if seq != expected_seq:
            return _broken(checked, seq, "sequence_gap")
        if prev != expected_prev:
            return _broken(checked, seq, "prev_hash_mismatch")
        if compute_row_hash(prev, row) != stored:
            return _broken(checked, seq, "row_hash_mismatch")
        checked += 1
        expected_prev = stored
        expected_seq = seq + 1
    return {
        "ok": True,
        "checked": checked,
        "first_bad_seq": None,
        "problem": None,
        "head_hash": expected_prev,
        "checkpoints_bridged": bridged,
    }


def checkpoint_hash(prev_checkpoint_hash: str, cp: Any) -> str:
    """Chain hash over a checkpoint's fields (tamper evidence for the table)."""
    payload = {
        k: _norm(_get(cp, k))
        for k in ("from_seq", "through_seq", "anchor_before", "anchor_after", "row_count", "digest")
    }
    data = f"{prev_checkpoint_hash}|{json.dumps(payload, sort_keys=True, separators=(',', ':'))}"
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def range_digest(row_hashes: Iterable[str]) -> str:
    """sha256 over the purged rows' ``row_hash`` values, joined by newlines."""
    h = hashlib.sha256()
    for value in row_hashes:
        h.update((value or "").encode("ascii") + b"\n")
    return h.hexdigest()


def _broken(checked: int, seq: int | None, problem: str) -> dict[str, Any]:
    return {
        "ok": False,
        "checked": checked,
        "first_bad_seq": seq,
        "problem": problem,
        "head_hash": None,
        "checkpoints_bridged": 0,
    }
