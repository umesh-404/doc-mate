"""PDF handling with PyMuPDF: text layer first, page images only for scans.

A page whose text layer has at least ``MIN_TEXT_CHARS`` characters is read
from the PDF itself (no OCR, no model transcription). Pages without one are
rendered to PNG for the vision model. Quotes the model returns are located on
text pages with ``Page.search_for`` to give a real bounding box.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

logger = logging.getLogger("docmate.llm.pdf")

MIN_TEXT_CHARS = 20
RENDER_DPI = 150
#: Upper bounds for one rendered page. A PDF declares its own page size, so a
#: few hundred bytes can ask for a 200 x 200 inch page (about 2.7 GB of RGB at
#: 150 dpi). Large pages are rendered at a lower resolution instead; A4 and
#: Legal at RENDER_DPI stay well inside both limits.
MAX_RENDER_PIXELS = 16_000_000
MAX_RENDER_SIDE = 6000


@dataclass
class PdfPage:
    number: int  # 1-based
    text: str
    has_text: bool


@dataclass
class PdfContent:
    pages: list[PdfPage] = field(default_factory=list)
    truncated: bool = False

    @property
    def text_pages(self) -> list[PdfPage]:
        return [p for p in self.pages if p.has_text]

    @property
    def scanned_pages(self) -> list[PdfPage]:
        return [p for p in self.pages if not p.has_text]

    @property
    def text(self) -> str:
        return "\n\n".join(f"[page {p.number}]\n{p.text}" for p in self.text_pages)


def analyse(file_bytes: bytes, max_pages: int) -> PdfContent:
    import pymupdf  # noqa: PLC0415 - optional at import time

    out = PdfContent()
    with pymupdf.open(stream=file_bytes, filetype="pdf") as doc:
        out.truncated = doc.page_count > max_pages
        for index in range(min(doc.page_count, max_pages)):
            text = doc[index].get_text("text") or ""
            out.pages.append(
                PdfPage(number=index + 1, text=text.strip(), has_text=len(text.strip()) >= MIN_TEXT_CHARS)
            )
    return out


def render_pages(file_bytes: bytes, numbers: list[int], dpi: int = RENDER_DPI) -> list[bytes]:
    import pymupdf  # noqa: PLC0415

    images: list[bytes] = []
    with pymupdf.open(stream=file_bytes, filetype="pdf") as doc:
        for number in numbers:
            page = doc[number - 1]
            zoom = _render_zoom(page.rect.width, page.rect.height, dpi)
            pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom))
            images.append(pix.tobytes("png"))
    return images


def _render_zoom(width_pt: float, height_pt: float, dpi: int) -> float:
    """Scale factor for a page: ``dpi`` unless that exceeds the pixel caps."""
    zoom = dpi / 72
    width, height = max(width_pt, 1.0), max(height_pt, 1.0)
    zoom = min(zoom, MAX_RENDER_SIDE / max(width, height))
    zoom = min(zoom, (MAX_RENDER_PIXELS / (width * height)) ** 0.5)
    return max(zoom, 1e-3)


def find_quote_bbox(file_bytes: bytes, page_number: int | None, quote: str | None) -> list[float] | None:
    """Normalised [x0, y0, x1, y1] of ``quote`` on a text page, or None."""
    if not quote or not page_number:
        return None
    try:
        import pymupdf  # noqa: PLC0415

        with pymupdf.open(stream=file_bytes, filetype="pdf") as doc:
            if not 1 <= page_number <= doc.page_count:
                return None
            page = doc[page_number - 1]
            needle = " ".join(quote.split())[:120]
            rects = page.search_for(needle)
            if not rects:
                return None
            width, height = page.rect.width, page.rect.height
            x0 = min(r.x0 for r in rects) / width
            y0 = min(r.y0 for r in rects) / height
            x1 = max(r.x1 for r in rects) / width
            y1 = max(r.y1 for r in rects) / height
            return [round(max(0.0, x0), 4), round(max(0.0, y0), 4), round(min(1.0, x1), 4), round(min(1.0, y1), 4)]
    except Exception as exc:  # noqa: BLE001 - a missing box is not a failure
        logger.info("quote bbox lookup failed (%s)", type(exc).__name__)
        return None
