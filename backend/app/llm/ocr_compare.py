"""Cross-check a vision-LLM extraction against a second OCR engine.

Sarvam Vision returns text blocks, not fields, so each field the LLM
extracted (label, value, unit, dose) is looked up in the second engine's text:

* label: fuzzy (rapidfuzz ``partial_ratio`` >= ``LABEL_THRESHOLD``) against
  each line, because OCR splits and spaces words differently;
* value, unit, dose: the normalised token must appear on the line that best
  matches the label, or for values anywhere in the text.

Any field not confirmed makes the item ``agreement="disagree"``; the
alternatives are the numbers the second engine read on the matching line.
A disagreement forces the item into human review (it never auto-verifies)
and caps its confidence.
"""

from __future__ import annotations

import re

from rapidfuzz import fuzz

LABEL_THRESHOLD = 85.0
DISAGREE_CONFIDENCE_CAP = 0.5
_NUM = re.compile(r"\d+(?:[.,]\d+)?")


def _norm(text: str) -> str:
    text = (text or "").lower().replace("μ", "µ")
    return re.sub(r"\s+", " ", text).strip()


def _compact(text: str) -> str:
    return re.sub(r"[\s,]", "", _norm(text))


def _numbers(text: str) -> list[str]:
    out = []
    for raw in _NUM.findall(text or ""):
        raw = raw.replace(",", ".") if raw.count(",") == 1 and len(raw.split(",")[1]) <= 2 else raw.replace(",", "")
        if "." in raw:
            raw = raw.rstrip("0").rstrip(".")
        out.append(raw)
    return out


def _best_line(label: str, lines: list[str]) -> tuple[str | None, float]:
    best, score = None, 0.0
    for line in lines:
        s = fuzz.partial_ratio(_norm(label), _norm(line))
        if s > score:
            best, score = line, s
    return best, score


def compare_item(item: dict, second_text: str) -> dict:
    """Return the ``ocr`` data block for one item."""
    lines = [ln for ln in (second_text or "").splitlines() if ln.strip()]
    label = str(item.get("label") or "")
    line, score = _best_line(label, lines) if lines else (None, 0.0)
    fields: dict[str, bool] = {"label": score >= LABEL_THRESHOLD}
    scope = line if fields["label"] and line else ""
    alternatives: list[str] = []

    value = item.get("value")
    if value:
        nums = _numbers(str(value))
        if nums:
            haystack = _numbers(scope) if scope else _numbers(second_text)
            fields["value"] = all(n in haystack for n in nums)
            if not fields["value"] and scope:
                alternatives = [n for n in _numbers(scope) if n not in nums][:5]
        else:
            fields["value"] = _compact(str(value)) in _compact(scope or second_text)
    unit = item.get("unit")
    if unit:
        fields["unit"] = _compact(str(unit)) in _compact(scope or second_text)
    dose = ((item.get("data") or {}).get("raw") or {}).get("dose")
    if dose:
        fields["dose"] = all(n in _numbers(scope or second_text) for n in _numbers(str(dose)) or ["x"])

    agree = all(fields.values())
    return {
        "engines": ["gemini", "sarvam"],
        "agreement": "agree" if agree else "disagree",
        "alternatives": alternatives,
        "fields": fields,
        "label_score": round(score, 1),
    }


def single_engine(engine: str = "gemini", status: str | None = None) -> dict:
    out = {"engines": [engine], "agreement": "single", "alternatives": []}
    if status:
        out["secondary_status"] = status
    return out


def apply(items: list[dict], second_text: str | None, *, secondary_status: str | None = None) -> list[dict]:
    """Attach ``data.ocr`` to every item; force review on disagreement."""
    out = []
    for item in items:
        item = dict(item)
        data = dict(item.get("data") or {})
        if second_text is None:
            data["ocr"] = single_engine(status=secondary_status)
        else:
            ocr = compare_item(item, second_text)
            data["ocr"] = ocr
            if ocr["agreement"] == "disagree":
                reasons = data.setdefault("review_reasons", [])
                if "ocr_disagreement" not in reasons:
                    reasons.append("ocr_disagreement")
                conf = item.get("confidence")
                if conf is None or conf > DISAGREE_CONFIDENCE_CAP:
                    item["confidence"] = DISAGREE_CONFIDENCE_CAP
        item["data"] = data
        out.append(item)
    return out
