"""Source locations for summary citations: page, box and quote.

A summary line cites a document. Where the line comes from an extracted
clinical item, the item's own ``data["citation"]`` (written by the extraction
layer: ``{page, bbox, quote}``) says where on the document the value is, so
the source viewer can open the right page and highlight it.

The LLM may also return a location for a citation. That location is used
only when no cited item supplies one, and only after validation: the page
must be a positive integer, the box must be normalised ``[x0, y0, x1, y1]``
inside 0..1, and a quote must appear in the cited document's own text, so a
model cannot put words in a source's mouth.
"""

from __future__ import annotations

import math
import re
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import ClinicalItem

QUOTE_MAX_CHARS = 200

_WS = re.compile(r"\s+")


def _norm(text: str) -> str:
    return _WS.sub(" ", text).strip().casefold()


def clean_page(value) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int) and value >= 1:
        return value
    if isinstance(value, float) and value.is_integer() and value >= 1:
        return int(value)
    return None


def clean_bbox(value) -> list[float] | None:
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        return None
    try:
        box = [float(v) for v in value]
    except (TypeError, ValueError):
        return None
    if any(math.isnan(v) or v < 0.0 or v > 1.0 for v in box):
        return None
    x0, y0, x1, y1 = box
    if x1 <= x0 or y1 <= y0:
        return None
    return box


def clean_quote(value) -> str | None:
    if not isinstance(value, str):
        return None
    quote = _WS.sub(" ", value).strip()
    return quote[:QUOTE_MAX_CHARS] or None


def item_locations(db: Session, context: list[dict]) -> dict[str, dict]:
    """``{item_id: {page, bbox, quote}}`` for the facts that carry one."""
    ids: list[uuid.UUID] = []
    for fact in context:
        try:
            ids.append(uuid.UUID(str(fact.get("item_id"))))
        except (TypeError, ValueError):
            continue
    if not ids:
        return {}
    out: dict[str, dict] = {}
    rows = db.execute(select(ClinicalItem.id, ClinicalItem.data).where(ClinicalItem.id.in_(ids)))
    for item_id, data in rows:
        raw = (data or {}).get("citation") if isinstance(data, dict) else None
        if not isinstance(raw, dict):
            continue
        loc = {
            "page": clean_page(raw.get("page")),
            "bbox": clean_bbox(raw.get("bbox")),
            "quote": clean_quote(raw.get("quote")),
        }
        if any(v is not None for v in loc.values()):
            out[str(item_id)] = loc
    return out


def _best_fact(text: str, facts: list[dict]) -> dict | None:
    """The cited document's fact this line is about: its label appears in the
    line (its value too, to break ties). No label match, no location: a wrong
    highlight is worse than none."""
    line = _norm(text)
    best, best_score = None, 0
    for fact in facts:
        label = _norm(str(fact.get("label") or ""))
        if not label or label not in line:
            continue
        value = _norm(str(fact.get("value") or ""))
        score = len(label) + (1000 if value and value in line else 0)
        if score > best_score:
            best, best_score = fact, score
    return best


def _document_text(facts: list[dict], locations: dict[str, dict]) -> str:
    parts: list[str] = []
    for fact in facts:
        parts.extend(str(fact.get(k) or "") for k in ("label", "value", "unit"))
        loc = locations.get(str(fact.get("item_id")))
        if loc and loc.get("quote"):
            parts.append(loc["quote"])
    return _norm(" ".join(parts))


def attach_locations(
    sections: list[dict], context: list[dict], locations: dict[str, dict]
) -> list[dict]:
    """Fill ``page``/``bbox``/``quote`` on every citation of every line.

    ``context`` is what the summary was generated from (verified facts and
    narrative prose); only those facts can supply or vouch for a location.
    """
    by_doc: dict[str, list[dict]] = {}
    for fact in context:
        by_doc.setdefault(str(fact.get("document_id")), []).append(fact)
    doc_text = {doc: _document_text(facts, locations) for doc, facts in by_doc.items()}

    for section in sections:
        for item in section.get("items", []) or []:
            cites: list[dict] = []
            for cite in item.get("citations") or []:
                doc_id = str(cite.get("document_id"))
                located = [
                    f for f in by_doc.get(doc_id, []) if str(f.get("item_id")) in locations
                ]
                fact = _best_fact(str(item.get("text") or ""), located)
                if fact is not None:
                    loc = locations[str(fact["item_id"])]
                    page, bbox, quote = loc["page"], loc["bbox"], loc["quote"]
                else:
                    # The model's own location, validated against the source.
                    page = clean_page(cite.get("page"))
                    bbox = clean_bbox(cite.get("bbox")) if page is not None else None
                    quote = clean_quote(cite.get("quote"))
                    if quote is not None and _norm(quote) not in doc_text.get(doc_id, ""):
                        quote = None
                cites.append(
                    {
                        "document_id": cite.get("document_id"),
                        "label": cite.get("label") or "Source",
                        "page": page,
                        "bbox": bbox,
                        "quote": quote,
                    }
                )
            item["citations"] = cites
    return sections
