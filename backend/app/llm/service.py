"""Public, provider-agnostic AI API used by the rest of the backend.

Feature code imports only from here, never from :mod:`app.llm.provider`,
:mod:`app.llm.sarvam` or a provider SDK. Stub vs real is decided by
configuration (:attr:`Settings.llm_stub_mode`).

Contract:
  * ``extract_document(file_bytes, mime, doc_type, seed=None, *, document_id=None,
    filename=None)`` -> {"extracted_text": str, "items": [ {kind, label, value,
    unit, date, confidence, data}, ... ], "model": str}
  * ``generate_summary(patient, items)`` -> [ {key, title, items:[...]}, ... ]
  * ``embed(texts)`` -> list[list[float]]  (length EMBEDDING_DIM each)
  * ``judge_lines(pairs)`` -> {id: {"verdict", "reason"}}  (real mode only)
  * ``speech_to_text(audio, filename, lang)`` / ``translate(text, lang)``
    -> results, or None when no real engine is configured.
"""

from __future__ import annotations

import logging

from app.core.config import settings
from app.llm import stub

logger = logging.getLogger("docmate.llm")

STUB_MODEL = "stub/deterministic"


def is_stub_mode() -> bool:
    """Whether the deterministic offline stubs are in effect."""
    return settings.llm_stub_mode


def extract_document(
    file_bytes: bytes,
    mime: str | None,
    doc_type: str,
    seed: str | None = None,
    *,
    document_id: str | None = None,
    filename: str | None = None,
) -> dict:
    """Extract text + structured clinical items from a document."""
    if is_stub_mode():
        result = stub.extract_document(file_bytes, mime, doc_type, seed=seed)
        result.setdefault("model", STUB_MODEL)
        return result
    from app.llm import extraction  # noqa: PLC0415

    return extraction.extract_document(
        file_bytes, mime, doc_type, document_id=document_id, filename=filename
    )


def generate_summary(patient: dict, items: list[dict]) -> list[dict]:
    """Generate citation-backed summary sections from grounded facts."""
    if is_stub_mode():
        return stub.generate_summary(patient, items)
    from app.llm import provider  # noqa: PLC0415

    return provider.generate_summary(patient, items)


def embed(texts: list[str]) -> list[list[float]]:
    """Embed a batch of texts into EMBEDDING_DIM-length vectors."""
    if not texts:
        return []
    if is_stub_mode():
        return stub.embed(texts)
    from app.llm import provider  # noqa: PLC0415

    return provider.embed(texts)


def judge_lines(pairs: list[dict], summary_ref: str | None = None) -> dict[int, dict]:
    """LLM faithfulness verdicts. Raises in stub mode (callers use the lexical check)."""
    if is_stub_mode():
        raise RuntimeError("no judge model in stub mode")
    from app.llm import provider  # noqa: PLC0415

    return provider.judge_lines(pairs, summary_ref=summary_ref)


def speech_to_text(audio: bytes, filename: str | None, lang: str | None) -> dict | None:
    """Sarvam speech-to-text when SARVAM_API_KEY is set; None otherwise.

    Raises :class:`app.llm.sarvam.SarvamError` when the configured engine fails.
    """
    if not settings.sarvam_configured:
        return None
    from app.llm import sarvam  # noqa: PLC0415

    return sarvam.transcribe(audio, filename, lang)


def translate(text: str, lang: str) -> str | None:
    """Machine translation: Sarvam when configured, else the LLM, else None (stub).

    Raises on provider failure; the language layer then keeps the source text.
    """
    if settings.sarvam_configured:
        from app.llm import sarvam  # noqa: PLC0415

        return sarvam.translate(text, lang)
    if is_stub_mode():
        return None
    from app.llm import provider  # noqa: PLC0415

    return provider.translate_text(text, lang)
