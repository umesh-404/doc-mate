"""Deterministic shaping of extracted items into the ClinicalItem.data contract.

Runs on every extraction (stub or real) before items are stored, so the
``data`` keys the API and UI read are written in one place:

* ``value_num``: the numeric value, parsed from ``value``. Dates, dosing
  patterns ("1-0-1"), ranges and ratios are never parsed as values.
* units: spelling normalised ("mg/dl" -> "mg/dL", "/cumm" -> "/µL"). Units are
  never converted: a conversion would change the number a human verifies.
* ``reference_range``: parsed from the range printed on the report
  (``source="report"``); otherwise the app's typical-range table
  (``source="typical"``, which the UI must label as such).
* ``flag``: the flag printed on the report (H/L/N/A) when present, otherwise
  derived from the range.
* ``formulary`` for medications (app.formulary): an unknown or ambiguous name
  adds a ``review_reasons`` entry and is never replaced by a guess.
* ``citation``: page, a normalised bbox and a quote of at most 200 chars.
* ``extraction_model`` / ``extraction_version``.
"""

from __future__ import annotations

import re

from app.formulary import match_drug
from app.safety.alerts import _LAB_RANGES

EXTRACTION_VERSION = "2026.12-ai1"
QUOTE_MAX = 200

# --- values ---------------------------------------------------------------
_MONTHS = r"jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec"
_DATE_PATTERNS = [
    re.compile(r"^\d{4}[-/.]\d{1,2}[-/.]\d{1,2}"),  # 2024-06-12
    re.compile(r"^\d{1,2}[-/.]\d{1,2}[-/.]\d{2,4}$"),  # 12/06/2024, 12-6-24
    re.compile(rf"^\d{{1,2}}[\s\-/.]*(?:{_MONTHS})[a-z]*[\s\-/.,]*\d{{2,4}}$", re.I),
    re.compile(rf"^(?:{_MONTHS})[a-z]*[\s\-/.,]*\d{{1,2}}(?:[\s,]+\d{{2,4}})?$", re.I),
    re.compile(r"^\d{1,2}:\d{2}(?::\d{2})?\s*(?:am|pm)?$", re.I),  # times
]
_NUMBER = re.compile(r"^[<>≤≥]?\s*[-+]?\d+(?:[.,]\d+)?$")
_LEADING_NUMBER = re.compile(r"^\s*([<>≤≥]?)\s*([-+]?\d+(?:\.\d+)?)\s*([^\d\s].*)?$")


def looks_like_date(text: str | None) -> bool:
    value = (text or "").strip()
    return any(p.search(value) for p in _DATE_PATTERNS)


def parse_value_num(value: str | None) -> float | None:
    """A float only when ``value`` is a single plain number (optionally with a
    trailing unit or a < / > qualifier). Dates, times, dosing patterns
    ("1-0-1"), ranges ("4-6"), ratios ("120/80") and words return None."""
    if value is None:
        return None
    text = str(value).strip().replace("\u2212", "-")
    if not text or looks_like_date(text):
        return None
    if re.search(r"\d\s*[-/:]\s*\d", text):  # 1-0-1, 4-6, 120/80, 10:30
        return None
    # Indian lakh grouping or thousands separators: "1,50,000" / "150,000".
    if re.fullmatch(r"\d{1,3}(?:,\d{2,3})+(?:\.\d+)?", text):
        text = text.replace(",", "")
    match = _LEADING_NUMBER.match(text)
    if not match:
        return None
    tail = (match.group(3) or "").strip()
    if tail and re.search(r"\d", tail):
        return None
    try:
        return float(match.group(2))
    except ValueError:
        return None


# --- units ------------------------------------------------------------------
_UNIT_MAP = {
    "mg/dl": "mg/dL",
    "mgdl": "mg/dL",
    "mg%": "mg/dL",
    "g/dl": "g/dL",
    "gm/dl": "g/dL",
    "gms/dl": "g/dL",
    "gm%": "g/dL",
    "g%": "g/dL",
    "mmol/l": "mmol/L",
    "µmol/l": "µmol/L",
    "umol/l": "µmol/L",
    "meq/l": "mEq/L",
    "iu/l": "IU/L",
    "u/l": "U/L",
    "miu/l": "mIU/L",
    "µiu/ml": "µIU/mL",
    "uiu/ml": "µIU/mL",
    "ng/ml": "ng/mL",
    "pg/ml": "pg/mL",
    "ng/dl": "ng/dL",
    "µg/dl": "µg/dL",
    "ug/dl": "µg/dL",
    "mcg/dl": "µg/dL",
    "mm/hr": "mm/h",
    "mm/1st hr": "mm/h",
    "mmhg": "mmHg",
    "bpm": "/min",
    "/min": "/min",
    "fl": "fL",
    "pg": "pg",
    "%": "%",
    # 1 mm³ is exactly 1 µL, so these are spellings of one unit, not conversions.
    "/cumm": "/µL",
    "cells/cumm": "/µL",
    "/cu mm": "/µL",
    "/mm3": "/µL",
    "/µl": "/µL",
    "/ul": "/µL",
    "cells/µl": "/µL",
    "lakhs/cumm": "lakh/µL",
    "lakh/cumm": "lakh/µL",
    "million/cumm": "million/µL",
    "mill/cumm": "million/µL",
    "x10^3/µl": "10^3/µL",
    "10^3/µl": "10^3/µL",
    "10^3/ul": "10^3/µL",
    "x10^6/µl": "10^6/µL",
    "10^6/µl": "10^6/µL",
    "10^6/ul": "10^6/µL",
    "mg": "mg",
    "mcg": "mcg",
    "µg": "mcg",
    "ug": "mcg",
    "gm": "g",
    "g": "g",
    "ml": "mL",
    "iu": "IU",
    "kg": "kg",
    "cm": "cm",
}


def normalise_unit(unit: str | None) -> str | None:
    if unit is None:
        return None
    raw = str(unit).strip()
    if not raw:
        return None
    key = re.sub(r"\s+", "", raw.lower()).replace("μ", "µ")
    key_spaced = re.sub(r"\s+", " ", raw.lower()).replace("μ", "µ")
    return _UNIT_MAP.get(key) or _UNIT_MAP.get(key_spaced) or raw


# --- reference ranges and flags --------------------------------------------------
_RANGE_BETWEEN = re.compile(r"(-?\d+(?:\.\d+)?)\s*(?:-|–|to)\s*(-?\d+(?:\.\d+)?)")
_RANGE_UPPER = re.compile(r"(?:<|≤|<=|upto|up to|less than|below)\s*(\d+(?:\.\d+)?)", re.I)
_RANGE_LOWER = re.compile(r"(?:>|≥|>=|more than|above|greater than)\s*(\d+(?:\.\d+)?)", re.I)


def parse_reference_range(text: str | None) -> dict | None:
    raw = (text or "").strip()
    if not raw:
        return None
    low = high = None
    m = _RANGE_BETWEEN.search(raw)
    if m:
        low, high = float(m.group(1)), float(m.group(2))
        if low > high:
            low, high = None, None
    else:
        up = _RANGE_UPPER.search(raw)
        lo = _RANGE_LOWER.search(raw)
        if up:
            high = float(up.group(1))
        if lo:
            low = float(lo.group(1))
    return {"low": low, "high": high, "text": raw[:120], "source": "report"}


def typical_range(label: str | None) -> dict | None:
    name = (label or "").lower()
    for rng in _LAB_RANGES:
        if rng["match"] in name:
            return {
                "low": rng.get("low"),
                "high": rng.get("high"),
                "text": None,
                "source": "typical",
                "unit": rng.get("unit"),
            }
    return None


_FLAG_WORDS = {
    "h": "H",
    "high": "H",
    "hi": "H",
    "↑": "H",
    "l": "L",
    "low": "L",
    "lo": "L",
    "↓": "L",
    "n": "N",
    "normal": "N",
    "a": "A",
    "abnormal": "A",
    "*": "A",
    "critical": "A",
}


def normalise_flag(text: str | None) -> str | None:
    if text is None:
        return None
    key = str(text).strip().lower().strip("()[] ")
    return _FLAG_WORDS.get(key)


def derive_flag(value_num: float | None, rng: dict | None) -> str | None:
    if value_num is None or not rng:
        return None
    low, high = rng.get("low"), rng.get("high")
    if low is None and high is None:
        return None
    if high is not None and value_num > high:
        return "H"
    if low is not None and value_num < low:
        return "L"
    return "N"


# --- citations ---------------------------------------------------------------------
def clean_bbox(bbox) -> list[float] | None:
    if not isinstance(bbox, (list, tuple)) or len(bbox) != 4:
        return None
    try:
        x0, y0, x1, y1 = (float(v) for v in bbox)
    except (TypeError, ValueError):
        return None
    if not all(0.0 <= v <= 1.0 for v in (x0, y0, x1, y1)) or x1 <= x0 or y1 <= y0:
        return None
    return [round(x0, 4), round(y0, 4), round(x1, 4), round(y1, 4)]


def clean_citation(raw: dict | None) -> dict:
    raw = raw if isinstance(raw, dict) else {}
    page = raw.get("page")
    try:
        page = int(page) if page is not None else None
        if page is not None and page < 1:
            page = None
    except (TypeError, ValueError):
        page = None
    quote = raw.get("quote")
    quote = str(quote).strip()[:QUOTE_MAX] if quote else None
    return {"page": page, "bbox": clean_bbox(raw.get("bbox")), "quote": quote or None}


# --- the item pass -------------------------------------------------------------------
def _add_reason(data: dict, reason: str) -> None:
    reasons = data.setdefault("review_reasons", [])
    if reason not in reasons:
        reasons.append(reason)


def shape_item(item: dict, *, model: str, version: str = EXTRACTION_VERSION) -> dict:
    """Return a copy of ``item`` with the data contract keys filled in."""
    item = dict(item)
    data = dict(item.get("data") or {})
    raw = data.pop("raw", {}) if isinstance(data.get("raw"), dict) else {}
    kind = item.get("kind")

    # A date the model put in the value slot is moved out, never parsed.
    if item.get("value") and looks_like_date(str(item["value"])):
        if not item.get("date"):
            item["date"] = str(item["value"]).strip()
        item["value"] = None
        _add_reason(data, "date_in_value")

    item["unit"] = normalise_unit(item.get("unit"))

    if kind == "observation":
        value_num = parse_value_num(item.get("value"))
        data["value_num"] = value_num
        rng = parse_reference_range(raw.get("reference_range_text") or data.get("reference_range_text"))
        if rng is None or (rng["low"] is None and rng["high"] is None and not rng["text"]):
            typical = typical_range(item.get("label"))
            typical_unit = normalise_unit(typical.pop("unit", None)) if typical else None
            # A typical range only applies when the units agree.
            if typical and (not item.get("unit") or typical_unit == item.get("unit")):
                rng = typical
            else:
                rng = rng if rng and rng.get("text") else None
        data["reference_range"] = rng
        report_flag = normalise_flag(raw.get("report_flag") or data.get("report_flag"))
        data["flag"] = report_flag or derive_flag(value_num, rng)
    else:
        data.setdefault("value_num", None)

    if kind == "medication":
        match = match_drug(str(item.get("label") or ""))
        data["formulary"] = match.as_data()
        if not match.matched:
            _add_reason(data, "drug_not_in_formulary" if match.method != "ambiguous" else "drug_name_ambiguous")
        elif match.high_alert:
            _add_reason(data, "high_alert_medication")
        if raw.get("dose"):
            data["dose"] = str(raw["dose"]).strip()[:64]

    data["citation"] = clean_citation(raw.get("citation") or data.get("citation"))
    data.pop("reference_range_text", None)
    data.pop("report_flag", None)
    data["extraction_model"] = data.get("extraction_model") or model
    data["extraction_version"] = version
    item["data"] = data
    return item


def shape_items(items: list[dict], *, model: str) -> list[dict]:
    return [shape_item(it, model=model) for it in items or []]
