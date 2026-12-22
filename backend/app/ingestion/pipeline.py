"""Ingestion orchestrator.

Per uploaded document (PROJECT.md section 6a)::

    classify -> extract -> structure (ClinicalItems) -> chunk -> embed -> index

Runs synchronously against a DB session; the worker layer drives it in the
background. Follows the safety rules: extracted structured fields are stored
``verified=False`` (human-in-the-loop), a document that cannot be processed
becomes ``status=failed`` with a reason, and NO PHI is ever logged — only ids
and statuses.
"""

from __future__ import annotations

import hashlib
import logging
import uuid
from datetime import date, datetime, timezone

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.storage import get_object
from app.db.models import (
    Chunk,
    ClinicalItem,
    ClinicalItemKind,
    Document,
    DocumentStatus,
    DocumentType,
    ReviewStatus,
)
from app.fhir.mapping import citation_prefix_for
from app.ingestion.postprocess import shape_items
from app.llm import service as llm

logger = logging.getLogger("docmate.ingestion")


class PermanentIngestionError(Exception):
    """A failure retrying cannot fix (no file, unreadable input)."""


CHUNK_SIZE = 800
CHUNK_OVERLAP = 100

# Filename/mime hints used to classify documents typed as ``other``.
_EXT_HINTS: dict[str, DocumentType] = {
    ".pdf": DocumentType.lab_report,
    ".dcm": DocumentType.scan_film,
    ".txt": DocumentType.typed_note,
}
_KEYWORD_HINTS: list[tuple[str, DocumentType]] = [
    ("rx", DocumentType.prescription),
    ("prescription", DocumentType.prescription),
    ("lab", DocumentType.lab_report),
    ("report", DocumentType.lab_report),
    ("discharge", DocumentType.discharge_summary),
    ("xray", DocumentType.scan_film),
    ("x-ray", DocumentType.scan_film),
    ("mri", DocumentType.scan_film),
    ("ct", DocumentType.scan_film),
    ("scan", DocumentType.scan_film),
    ("note", DocumentType.typed_note),
]


def classify_doc_type(
    current: DocumentType,
    mime: str | None,
    filename: str | None,
) -> DocumentType:
    """Infer a document type when it was uploaded as ``other``."""
    if current != DocumentType.other:
        return current

    name = (filename or "").lower()
    for keyword, dtype in _KEYWORD_HINTS:
        if keyword in name:
            return dtype
    if "." in name:
        ext = "." + name.rsplit(".", 1)[1]
        if ext in _EXT_HINTS:
            return _EXT_HINTS[ext]
    if mime:
        if mime.startswith("image/"):
            return DocumentType.scan_film
        if mime == "application/pdf":
            return DocumentType.lab_report
        if mime.startswith("text/"):
            return DocumentType.typed_note
    return DocumentType.other


def chunk_text(
    text: str, size: int = CHUNK_SIZE, overlap: int = CHUNK_OVERLAP
) -> list[str]:
    """Split text into overlapping character windows for embedding."""
    text = (text or "").strip()
    if not text:
        return []
    if len(text) <= size:
        return [text]
    chunks: list[str] = []
    start = 0
    step = max(1, size - overlap)
    while start < len(text):
        chunks.append(text[start : start + size])
        start += step
    return chunks


def _parse_date(value: object) -> date | None:
    if isinstance(value, date):
        return value
    if isinstance(value, str) and value:
        try:
            return datetime.fromisoformat(value).date()
        except ValueError:
            try:
                return date.fromisoformat(value[:10])
            except ValueError:
                return None
    return None


def _citation_label(doc_type: DocumentType, effective: date | None) -> str:
    """Build a compact citation label, e.g. ``"Rx • 12 Jun"``."""
    prefix = citation_prefix_for(doc_type)
    if effective is None:
        return prefix
    return f"{prefix} • {effective.strftime('%d %b')}"


def extraction_key(kind: str, label: str, value: str | None, unit: str | None, eff: date | None) -> str:
    """Natural key of one extracted fact within its document.

    Re-running extraction on the same document produces the same key for the
    same fact, so re-ingestion updates instead of duplicating.
    """
    parts = [
        kind,
        " ".join(str(label).lower().split()),
        " ".join(str(value or "").lower().split()),
        str(unit or "").strip().lower(),
        eff.isoformat() if eff else "",
    ]
    return hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()


def _upsert_items(db: Session, document: Document, raw_items: list[dict]) -> tuple[int, list[float], list[date]]:
    """Replace this document's machine extractions, keeping human review.

    Per natural key: an existing row is kept (its review state, verifier and
    edits survive a re-run); a new key is inserted ``pending``; a key that is
    no longer extracted is deleted only if nobody reviewed it. Rows reviewed
    by a human (verified, edited or rejected) are never deleted here.
    """
    existing: dict[str, ClinicalItem] = {}
    for it in db.execute(
        select(ClinicalItem).where(ClinicalItem.source_document_id == document.id)
    ).scalars():
        if it.extraction_key is None:
            # Rows from before extraction keys existed: derive the key from
            # the original extracted values so they match on re-run.
            orig = it.original_values or {}
            it.extraction_key = extraction_key(
                it.kind.value,
                orig.get("label", it.label),
                orig.get("value", it.value),
                orig.get("unit", it.unit),
                _parse_date(orig.get("date")) if "date" in orig else it.effective_date,
            )
        existing[it.extraction_key] = it
    seen: set[str] = set()
    confidences: list[float] = []
    item_dates: list[date] = []
    for raw in raw_items:
        try:
            kind = ClinicalItemKind(str(raw.get("kind")))
        except ValueError:
            continue
        label = raw.get("label")
        if not label:
            continue
        label = str(label)[:512]
        value = str(raw["value"])[:512] if raw.get("value") else None
        unit = str(raw["unit"])[:64] if raw.get("unit") else None
        eff = _parse_date(raw.get("date"))
        conf = raw.get("confidence")
        conf = float(conf) if isinstance(conf, (int, float)) else None
        if eff:
            item_dates.append(eff)
        if conf is not None:
            confidences.append(conf)
        key = extraction_key(kind.value, label, value, unit, eff)
        if key in seen:
            continue  # the extractor repeated itself within one document
        seen.add(key)
        row = existing.get(key)
        if row is not None:
            if row.review_status == ReviewStatus.pending.value:
                row.confidence = conf
                row.data = raw.get("data")
            continue
        db.add(
            ClinicalItem(
                patient_id=document.patient_id,
                source_document_id=document.id,
                kind=kind,
                label=label,
                value=value,
                unit=unit,
                data=raw.get("data"),
                effective_date=eff,
                confidence=conf,
                verified=False,
                review_status=ReviewStatus.pending.value,
                extraction_key=key,
            )
        )
    for key, row in existing.items():
        if key not in seen and row.review_status == ReviewStatus.pending.value:
            db.delete(row)
    return len(seen), confidences, item_dates


def extract_document(db: Session, document: Document) -> int:
    """Classify, extract and structure one document (no commit, no chunks).

    Idempotent per document id. Raises on any failure; the caller decides
    whether that is a retry or a dead letter.
    """
    document.doc_type = classify_doc_type(
        document.doc_type, document.content_type, document.filename
    )
    if not document.storage_key:
        raise PermanentIngestionError("document has no stored file")
    file_bytes = get_object(document.storage_key)

    seed = f"{document.id}:{document.filename or ''}"
    result = llm.extract_document(
        file_bytes,
        document.content_type,
        document.doc_type.value,
        seed=seed,
        document_id=str(document.id),
        filename=document.filename,
    )
    document.extracted_text = result.get("extracted_text") or ""
    # Deterministic contract shaping (value_num, units, ranges, flags,
    # formulary, citation, model/version), identical for stub and real mode.
    items = shape_items(result.get("items") or [], model=result.get("model") or "unknown")
    count, confidences, item_dates = _upsert_items(db, document, items)
    document.confidence = (
        round(sum(confidences) / len(confidences), 3) if confidences else None
    )
    # Representative date for chunk citations, kept on the chunk anchors.
    document._doc_date = max(item_dates) if item_dates else None  # type: ignore[attr-defined]
    return count


def _document_date(db: Session, document: Document) -> date | None:
    cached = getattr(document, "_doc_date", None)
    if cached is not None:
        return cached
    dates = [
        d
        for (d,) in db.execute(
            select(ClinicalItem.effective_date).where(
                ClinicalItem.source_document_id == document.id,
                ClinicalItem.effective_date.is_not(None),
            )
        )
    ]
    return max(dates) if dates else None


def index_document_chunks(db: Session, document: Document) -> int:
    """Delete and rebuild this document's chunks + embeddings (no commit)."""
    db.execute(delete(Chunk).where(Chunk.document_id == document.id))
    doc_date = _document_date(db, document)
    citation_label = _citation_label(document.doc_type, doc_date)
    chunks = chunk_text(document.extracted_text or "")
    embeddings = llm.embed(chunks) if chunks else []
    for text, vector in zip(chunks, embeddings, strict=True):
        db.add(
            Chunk(
                patient_id=document.patient_id,
                document_id=document.id,
                text=text,
                embedding=vector,
                doc_type=document.doc_type,
                doc_date=doc_date,
                citation_anchor={
                    "label": citation_label,
                    "doc_type": document.doc_type.value,
                    "date": doc_date.isoformat() if doc_date else None,
                },
            )
        )
    return len(chunks)


def safe_error_reason(exc: BaseException) -> str:
    """Error text safe to store and show: the exception type and a coded hint,
    never the message (which may quote document content)."""
    if isinstance(exc, PermanentIngestionError):
        return f"{type(exc).__name__}: {exc}"[:500]
    return f"{type(exc).__name__}: processing failed"


def ingest_document(db: Session, document: Document) -> Document:
    """Run the full pipeline for one document in-place (extract + index).

    Used by eager mode and scripts. The queue path (app.workers.tasks) runs
    the same two steps as separate ``ocr`` and ``embed`` jobs with retries.
    """
    document.status = DocumentStatus.processing
    document.processing_started_at = datetime.now(timezone.utc)
    document.processing_attempts = (document.processing_attempts or 0) + 1
    db.add(document)
    db.commit()

    try:
        count = extract_document(db, document)
        chunks = index_document_chunks(db, document)
        document.status = DocumentStatus.extracted
        document.error_reason = None
        document.processed_at = datetime.now(timezone.utc)
        db.add(document)
        db.commit()
        db.refresh(document)
        logger.info(
            "ingested document id=%s status=%s items=%d chunks=%d",
            document.id,
            document.status.value,
            count,
            chunks,
        )
        return document

    except Exception as exc:  # noqa: BLE001 - fail loud, but never leak PHI into logs
        db.rollback()
        document = db.get(Document, document.id) or document
        document.status = DocumentStatus.failed
        document.error_reason = safe_error_reason(exc)
        db.add(document)
        db.commit()
        logger.warning(
            "ingestion failed document id=%s error_type=%s",
            document.id,
            type(exc).__name__,
        )
        return document


def ingest_document_by_id(db: Session, document_id: uuid.UUID) -> Document | None:
    """Load a document by id and run ingestion; returns it or None if missing."""
    document = db.get(Document, document_id)
    if document is None:
        logger.warning("ingestion skipped: document id=%s not found", document_id)
        return None
    return ingest_document(db, document)
