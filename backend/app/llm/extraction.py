"""Real-mode document extraction: text layer, vision model, second OCR engine.

Routing per document:

* **PDF pages with a text layer** are read with PyMuPDF. That text is the
  document's ``extracted_text``; no model transcribes it. The model only
  structures it into items, and quotes are located on the page for a real
  bounding box.
* **Images and scanned PDF pages** go to the vision model (Gemini on Vertex)
  as page images, with a strict JSON schema. When ``SARVAM_VISION_ENABLED``
  is on, Sarvam Vision reads the same file and every field is cross-checked
  (:mod:`app.llm.ocr_compare`); a disagreement sends the item to review with
  the alternatives Sarvam read.
* **Plain text** is structured directly.

Raises :class:`app.llm.provider.LLMProviderError` on any provider failure, so
the document is marked failed rather than filled with guesses.
"""

from __future__ import annotations

import logging

from app.core.config import settings
from app.llm import ocr_compare, pdf, provider
from app.llm.provider import LLMProviderError

logger = logging.getLogger("docmate.llm.extraction")

MAX_PDF_PAGES = 12

_CONTENT_TYPE_HINT = {
    "prescription": "mixed",
    "discharge_summary": "mixed",
    "lab_report": "printed",
    "typed_note": "printed",
}


def _engine_name(model: str) -> str:
    return "gemini" if "gemini" in model else model.split("/")[-1]


def _decode_text(file_bytes: bytes) -> str:
    return file_bytes.decode("utf-8", errors="replace")


def _to_contract_item(raw: dict, model: str) -> dict:
    """ExtractedItem -> the pipeline's item shape, raw evidence under data.raw."""
    return {
        "kind": raw["kind"],
        "label": raw["label"].strip(),
        "value": (raw.get("value") or "").strip() or None,
        "unit": (raw.get("unit") or "").strip() or None,
        "date": (raw.get("date") or "").strip() or None,
        "confidence": round(float(raw["confidence"]), 3),
        "data": {
            "stub": False,
            "extraction_model": model,
            "raw": {
                "reference_range_text": raw.get("reference_range_text"),
                "report_flag": raw.get("report_flag"),
                "dose": raw.get("dose"),
                "citation": {"page": raw.get("page"), "bbox": raw.get("bbox"), "quote": raw.get("quote")},
            },
        },
    }


def _bbox_from_blocks(quote: str | None, label: str, pages: list[dict]) -> tuple[int | None, list | None]:
    from rapidfuzz import fuzz  # noqa: PLC0415

    needle = (quote or label or "").lower()
    if not needle:
        return None, None
    best = (0.0, None, None)
    for page in pages:
        for block in page.get("blocks", []):
            score = fuzz.partial_ratio(needle, block["text"].lower())
            if score > best[0]:
                best = (score, page.get("page"), block.get("bbox"))
    return (best[1], best[2]) if best[0] >= 90 else (None, None)


def extract_document(
    file_bytes: bytes,
    mime: str | None,
    doc_type: str,
    *,
    document_id: str | None = None,
    filename: str | None = None,
) -> dict:
    mime = (mime or "application/octet-stream").lower()
    hint = (
        f"Document type hint: {doc_type}. Extract the clinical facts. Follow the rules exactly. "
        "Never use a date as a value."
    )
    text_layer: str | None = None
    needs_ocr = False
    content: object
    pdf_info = None

    if mime == "application/pdf":
        try:
            pdf_info = pdf.analyse(file_bytes, MAX_PDF_PAGES)
        except Exception as exc:  # noqa: BLE001 - unreadable PDF is a permanent failure
            raise LLMProviderError(f"could not open PDF: {type(exc).__name__}") from exc
        parts: list = [{"type": "text", "text": hint}]
        if pdf_info.text_pages:
            text_layer = pdf_info.text
            parts.append({"type": "text", "text": "Text layer of the PDF (pages marked):\n\n" + text_layer})
        if pdf_info.scanned_pages:
            needs_ocr = True
            numbers = [p.number for p in pdf_info.scanned_pages]
            parts.append({"type": "text", "text": f"Scanned page images follow: pages {numbers}."})
            for png in pdf.render_pages(file_bytes, numbers):
                parts.append(provider.image_part(png, "image/png"))
        content = parts if len(parts) > 1 else hint
    elif mime.startswith("image/"):
        needs_ocr = True
        content = [{"type": "text", "text": hint}, provider.image_part(file_bytes, mime)]
    else:
        text_layer = _decode_text(file_bytes)
        content = f"{hint}\n\nDocument text:\n\n{text_layer}"

    result = provider.extract_structured(content, doc_type, document_id=document_id)
    model = result["model"]
    items = [_to_contract_item(raw, model) for raw in result["items"]]

    # Real boxes for quotes on text-layer pages.
    if pdf_info is not None and pdf_info.text_pages:
        text_numbers = {p.number for p in pdf_info.text_pages}
        for item in items:
            cit = item["data"]["raw"]["citation"]
            page = cit.get("page")
            if page in text_numbers:
                box = pdf.find_quote_bbox(file_bytes, page, cit.get("quote") or item["label"])
                cit["bbox"] = box  # a model-guessed box on a text page is never kept

    second_text: str | None = None
    secondary_status: str | None = None
    if needs_ocr and settings.sarvam_vision_enabled:
        from app.llm import sarvam  # noqa: PLC0415

        try:
            parsed = sarvam.parse_document(
                file_bytes,
                mime,
                filename or "document",
                content_type=_CONTENT_TYPE_HINT.get(doc_type, "mixed"),
            )
            second_text = parsed["text"]
            for item in items:
                cit = item["data"]["raw"]["citation"]
                page, box = _bbox_from_blocks(cit.get("quote"), item["label"], parsed["pages"])
                if box is not None:
                    cit["bbox"], cit["page"] = box, cit.get("page") or page
        except sarvam.SarvamError as exc:
            if settings.sarvam_vision_required:
                raise LLMProviderError(f"second OCR engine failed: {type(exc).__name__}") from exc
            secondary_status = "error"
            logger.warning("sarvam vision failed document=%s (%s); single engine", document_id, type(exc).__name__)

    engine = _engine_name(model)
    if not needs_ocr:
        items = [dict(it, data={**it["data"], "ocr": ocr_compare.single_engine("pdf_text_layer" if pdf_info else "text")}) for it in items]
    else:
        items = ocr_compare.apply(items, second_text, secondary_status=secondary_status)
        if second_text is None:
            for it in items:
                it["data"]["ocr"]["engines"] = [engine]

    transcription = result.get("transcription") or ""
    if text_layer is not None and needs_ocr:
        extracted_text = text_layer + "\n\n" + transcription
    elif text_layer is not None:
        extracted_text = text_layer
    else:
        extracted_text = transcription
    logger.info(
        "extracted document=%s items=%d dropped=%d text_layer=%s ocr=%s second_engine=%s",
        document_id,
        len(items),
        result.get("dropped", 0),
        text_layer is not None,
        needs_ocr,
        "sarvam" if second_text is not None else (secondary_status or "off"),
    )
    return {"extracted_text": extracted_text.strip(), "items": items, "model": model}
