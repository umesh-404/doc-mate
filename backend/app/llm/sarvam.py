"""Sarvam API client: Sarvam Vision (Doc AI Parse), speech-to-text, translate.

Request and response shapes follow Sarvam's official Python SDK
(``sarvamai`` 0.1.52 on PyPI, generated from Sarvam's API definition), read
on 22 Dec 2026; docs.sarvam.ai itself was not reachable from the build
environment:

* auth: header ``api-subscription-key``; base URL ``https://api.sarvam.ai``.
* Parse (Sarvam Vision): ``POST /doc-ai/v1/job/parse`` (multipart ``file``,
  ``language``, ``output_format``, ``content_type``, ``model``) returns
  ``{job_id, status, run_id}``; poll ``GET /doc-ai/v1/job/{job_id}/status``
  until ``completed | partially_completed | failed | rejected``; then
  ``GET /doc-ai/v1/job/{job_id}/results`` returns ``{type: "digitise",
  documents: [{pages: [{page_num, blocks: [{text, layout_tag,
  reading_order, bbox_norm}]}]}]}`` with ``bbox_norm`` = [x1, y1, x2, y2]
  in 0..1.
* Speech-to-text: ``POST /speech-to-text`` (multipart ``file``, ``model``,
  ``mode``, ``language_code``) returns ``{request_id, transcript,
  language_code, language_probability}``. The REST endpoint takes audio
  under 30 seconds.
* Translate: ``POST /translate`` (JSON ``input``, ``source_language_code``,
  ``target_language_code``, ``model``, ``mode``, ``numerals_format``)
  returns ``{request_id, translated_text, source_language_code}``. Input is
  at most 2000 characters for sarvam-translate:v1 (1000 for mayura:v1).

The key comes from ``SARVAM_API_KEY`` and is never logged. Every request is
checked against the residency allow-list first. Errors carry the HTTP status
only, never the body (it can echo patient text).
"""

from __future__ import annotations

import json
import logging
import time

import httpx

from app.core.config import settings
from app.llm.residency import assert_url_allowed

logger = logging.getLogger("docmate.llm.sarvam")

TERMINAL_STATUSES = frozenset({"completed", "partially_completed", "failed", "rejected"})
TRANSLATE_MAX_CHARS = {"sarvam-translate:v1": 2000, "mayura:v1": 1000}
_RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})

# App language codes -> Sarvam BCP-47 codes (Odia is "od-IN" at Sarvam).
LANGUAGE_CODES = {
    "en": "en-IN",
    "hi": "hi-IN",
    "bn": "bn-IN",
    "gu": "gu-IN",
    "kn": "kn-IN",
    "ml": "ml-IN",
    "mr": "mr-IN",
    "or": "od-IN",
    "od": "od-IN",
    "pa": "pa-IN",
    "ta": "ta-IN",
    "te": "te-IN",
    "as": "as-IN",
    "ur": "ur-IN",
}


class SarvamError(RuntimeError):
    """A Sarvam call failed. The message never contains request content."""


def to_sarvam_language(code: str | None) -> str | None:
    if not code:
        return None
    code = code.strip()
    if code.endswith("-IN"):
        return code
    return LANGUAGE_CODES.get(code.lower())


def _client() -> httpx.Client:
    key = settings.sarvam_api_key()
    if not key:
        raise SarvamError("SARVAM_API_KEY is not set")
    base = settings.sarvam_base_url.rstrip("/")
    assert_url_allowed(base)
    return httpx.Client(
        base_url=base,
        headers={"api-subscription-key": key},
        timeout=settings.sarvam_timeout_seconds,
    )


def _request(client: httpx.Client, method: str, path: str, **kwargs) -> dict:
    """One call with bounded retries on 429/5xx/network errors."""
    attempts = max(1, settings.llm_max_retries + 1)
    last: str = "no attempt"
    for attempt in range(attempts):
        try:
            resp = client.request(method, path, **kwargs)
        except httpx.HTTPError as exc:
            last = type(exc).__name__
        else:
            if 200 <= resp.status_code < 300:
                try:
                    return resp.json()
                except ValueError as exc:
                    raise SarvamError(f"sarvam {path}: invalid JSON reply") from exc
            last = f"HTTP {resp.status_code}"
            if resp.status_code not in _RETRY_STATUSES:
                break
        if attempt + 1 < attempts:
            time.sleep(min(8.0, 0.5 * 2**attempt))
    raise SarvamError(f"sarvam {path.split('/')[0] or path}: {last}")


# ---------------------------------------------------------------------------
# Sarvam Vision (Doc AI Parse)
# ---------------------------------------------------------------------------
def parse_document(
    file_bytes: bytes, mime: str, filename: str = "document", content_type: str = "mixed"
) -> dict:
    """OCR a document with Sarvam Vision.

    Returns ``{"text": str, "pages": [{"page": int, "blocks": [{"text",
    "bbox"}]}], "job_id": str}``. Raises :class:`SarvamError` on failure or
    timeout.
    """
    with _client() as client:
        started = _request(
            client,
            "POST",
            "doc-ai/v1/job/parse",
            files={"file": (filename, file_bytes, mime)},
            data={
                "language": settings.sarvam_vision_language,
                "output_format": "json",
                "content_type": content_type,
                "model": settings.sarvam_vision_model,
            },
        )
        job_id = started.get("job_id")
        if not job_id:
            raise SarvamError("sarvam parse: no job_id in reply")
        deadline = time.monotonic() + settings.sarvam_vision_max_wait_seconds
        status = str(started.get("status") or "")
        while status not in TERMINAL_STATUSES:
            if time.monotonic() > deadline:
                raise SarvamError("sarvam parse: timed out waiting for the job")
            time.sleep(settings.sarvam_vision_poll_seconds)
            status = str(_request(client, "GET", f"doc-ai/v1/job/{job_id}/status").get("status") or "")
        if status not in ("completed", "partially_completed"):
            raise SarvamError(f"sarvam parse: job {status}")
        results = _request(client, "GET", f"doc-ai/v1/job/{job_id}/results")
    pages: list[dict] = []
    for doc in results.get("documents") or []:
        for page in doc.get("pages") or []:
            blocks = sorted(page.get("blocks") or [], key=lambda b: b.get("reading_order") or 0)
            pages.append(
                {
                    "page": page.get("page_num"),
                    "blocks": [
                        {"text": str(b.get("text") or ""), "bbox": b.get("bbox_norm")}
                        for b in blocks
                        if b.get("text")
                    ],
                }
            )
    text = "\n".join(b["text"] for p in pages for b in p["blocks"])
    logger.info("sarvam parse job=%s status=%s pages=%d", job_id, status, len(pages))
    return {"text": text, "pages": pages, "job_id": job_id, "status": status}


# ---------------------------------------------------------------------------
# Speech-to-text
# ---------------------------------------------------------------------------
def transcribe(audio: bytes, filename: str | None, lang: str | None, keyterms: list[str] | None = None) -> dict:
    data = {
        "model": settings.sarvam_stt_model,
        "mode": "transcribe",
        "language_code": to_sarvam_language(lang) or "unknown",
    }
    if keyterms and settings.sarvam_stt_model == "saaras:v4":
        data["keyterms"] = json.dumps([k[:64] for k in keyterms[:50]])
    with _client() as client:
        reply = _request(
            client,
            "POST",
            "speech-to-text",
            files={"file": (filename or "audio.wav", audio, "application/octet-stream")},
            data=data,
        )
    transcript = reply.get("transcript")
    if not isinstance(transcript, str):
        raise SarvamError("sarvam speech-to-text: no transcript in reply")
    return {
        "text": transcript.strip(),
        "lang": reply.get("language_code") or to_sarvam_language(lang) or "unknown",
        "confidence": reply.get("language_probability"),
        "request_id": reply.get("request_id"),
    }


# ---------------------------------------------------------------------------
# Translate
# ---------------------------------------------------------------------------
def translate(text: str, target: str, source: str = "en") -> str:
    model = settings.sarvam_translate_model
    limit = TRANSLATE_MAX_CHARS.get(model, 1000)
    if len(text) > limit:
        raise SarvamError("sarvam translate: input longer than the model limit")
    target_code, source_code = to_sarvam_language(target), to_sarvam_language(source)
    if not target_code or not source_code:
        raise SarvamError("sarvam translate: unsupported language")
    with _client() as client:
        reply = _request(
            client,
            "POST",
            "translate",
            json={
                "input": text,
                "source_language_code": source_code,
                "target_language_code": target_code,
                "model": model,
                "mode": "formal",
                "numerals_format": "international",
            },
        )
    out = reply.get("translated_text")
    if not isinstance(out, str) or not out.strip():
        raise SarvamError("sarvam translate: empty reply")
    return out
