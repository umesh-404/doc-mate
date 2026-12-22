"""Upload validation: size cap, magic-byte type allow-list, filename hygiene,
and an optional ClamAV scan.

* **Size.** :func:`read_limited` reads an ``UploadFile`` in chunks and stops
  with 413 as soon as ``MAX_UPLOAD_MB`` is exceeded; the ASGI
  :class:`app.core.middleware.BodySizeLimitMiddleware` already refuses an
  oversized request body before multipart parsing even starts.
* **Type.** The client's ``Content-Type`` is ignored. :func:`sniff` identifies
  the file from its leading bytes and only allow-listed kinds pass. The stored
  content type is the sniffed one.
* **Filename.** :func:`sanitize_filename` keeps a short, safe display name
  (no paths, control characters or shell/HTML metacharacters).
* **Malware.** With ``CLAMAV_HOST`` set, the bytes are streamed to ``clamd``
  (``INSTREAM``) through the maintained ``clamav-client`` package. A detection
  is refused with 422; a scanner error is refused with 503 (fail closed).
"""

from __future__ import annotations

import io
import logging
import re
import unicodedata
from dataclasses import dataclass

from fastapi import UploadFile, status
from starlette.concurrency import run_in_threadpool

from app.core.config import settings
from app.core.errors import api_error

logger = logging.getLogger("docmate.uploads")

CHUNK_SIZE = 1024 * 1024


@dataclass(frozen=True)
class FileKind:
    kind: str
    mime: str
    extension: str


PDF = FileKind("pdf", "application/pdf", "pdf")
JPEG = FileKind("jpeg", "image/jpeg", "jpg")
PNG = FileKind("png", "image/png", "png")
WEBP = FileKind("webp", "image/webp", "webp")
HEIC = FileKind("heic", "image/heic", "heic")
DICOM = FileKind("dicom", "application/dicom", "dcm")
TEXT = FileKind("text", "text/plain", "txt")
WAV = FileKind("wav", "audio/wav", "wav")
MP3 = FileKind("mp3", "audio/mpeg", "mp3")
OGG = FileKind("ogg", "audio/ogg", "ogg")
WEBM = FileKind("webm", "audio/webm", "webm")
M4A = FileKind("m4a", "audio/mp4", "m4a")
FLAC = FileKind("flac", "audio/flac", "flac")
AAC = FileKind("aac", "audio/aac", "aac")
AMR = FileKind("amr", "audio/amr", "amr")

#: Kinds accepted as clinical documents (POST /documents).
DOCUMENT_KINDS = frozenset({"pdf", "jpeg", "png", "webp", "heic", "dicom", "text"})
#: Kinds accepted as speech (voice intake, consult capture).
AUDIO_KINDS = frozenset({"wav", "mp3", "ogg", "webm", "m4a", "flac", "aac", "amr"})

_HEIC_BRANDS = {b"heic", b"heix", b"heim", b"heis", b"hevc", b"hevx", b"mif1", b"msf1"}
_M4A_BRANDS = {b"M4A ", b"M4B ", b"mp42", b"isom", b"mp41", b"iso2", b"dash"}


def sniff(head: bytes) -> FileKind | None:
    """Identify a file from its first bytes (>= 132 bytes for DICOM)."""
    if head.startswith(b"%PDF-"):
        return PDF
    if head.startswith(b"\xff\xd8\xff"):
        return JPEG
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return PNG
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return WEBP
    if head[:4] == b"RIFF" and head[8:12] == b"WAVE":
        return WAV
    if head[4:8] == b"ftyp":
        brand = head[8:12]
        if brand in _HEIC_BRANDS:
            return HEIC
        if brand in _M4A_BRANDS:
            return M4A
    if len(head) >= 132 and head[128:132] == b"DICM":
        return DICOM
    if head.startswith(b"OggS"):
        return OGG
    if head.startswith(b"\x1a\x45\xdf\xa3"):
        return WEBM
    if head.startswith(b"fLaC"):
        return FLAC
    if head.startswith(b"#!AMR"):
        return AMR
    if head.startswith(b"ID3"):
        return MP3
    if len(head) >= 2 and head[0] == 0xFF:
        if head[1] in (0xF1, 0xF9):
            return AAC
        if head[1] & 0xE0 == 0xE0:
            return MP3
    if _looks_like_text(head):
        return TEXT
    return None


def _looks_like_text(head: bytes) -> bool:
    if not head or b"\x00" in head:
        return False
    try:
        decoded = head.decode("utf-8")
    except UnicodeDecodeError:
        # The sniff window may cut a multi-byte character in half.
        try:
            decoded = head[:-3].decode("utf-8")
        except UnicodeDecodeError:
            return False
    controls = sum(1 for ch in decoded if unicodedata.category(ch) == "Cc" and ch not in "\r\n\t\f")
    return controls == 0


_UNSAFE = re.compile(r"[^\w.\-()]+", re.UNICODE)


def sanitize_filename(name: str | None, *, default: str = "upload") -> str:
    """A display-safe basename: no directories, controls or metacharacters."""
    raw = unicodedata.normalize("NFKC", str(name or ""))
    raw = raw.replace("\\", "/").rsplit("/", 1)[-1]
    raw = "".join(ch for ch in raw if unicodedata.category(ch)[0] != "C")
    raw = _UNSAFE.sub("_", raw).strip(" ._")
    raw = re.sub(r"_+", "_", raw)
    if not raw:
        raw = default
    if len(raw) > 120:
        stem, dot, ext = raw.rpartition(".")
        raw = (stem[:110] + dot + ext[:8]) if dot else raw[:120]
    return raw


async def read_limited(upload: UploadFile, *, max_bytes: int | None = None) -> bytes:
    """Read the whole upload, refusing with 413 once ``max_bytes`` is passed."""
    limit = max_bytes if max_bytes is not None else settings.max_upload_mb * 1024 * 1024
    buf = io.BytesIO()
    total = 0
    while True:
        chunk = await upload.read(CHUNK_SIZE)
        if not chunk:
            break
        total += len(chunk)
        if total > limit:
            raise api_error(
                status.HTTP_413_CONTENT_TOO_LARGE,
                "file_too_large",
                f"File exceeds the {limit // (1024 * 1024)} MB limit",
            )
        buf.write(chunk)
    return buf.getvalue()


def validate_kind(data: bytes, allowed: frozenset[str]) -> FileKind:
    if not data:
        raise api_error(status.HTTP_400_BAD_REQUEST, "empty_file", "The uploaded file is empty")
    kind = sniff(data[:512])
    if kind is None or kind.kind not in allowed:
        raise api_error(
            status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            "unsupported_file_type",
            "This file type is not accepted",
            allowed=sorted(allowed),
        )
    return kind


def _scanner():
    from clamav_client.clamd import ClamdNetworkSocket

    return ClamdNetworkSocket(
        host=settings.clamav_host or "127.0.0.1",
        port=int(settings.clamav_port),
        timeout=float(settings.clamav_timeout_seconds),
    )


def scan(data: bytes) -> str:
    """Scan ``data`` with clamd when configured. Returns ``clean`` or ``skipped``.

    Raises 422 on a detection and 503 if the scanner cannot give a verdict.
    """
    mode = settings.upload_scan_mode
    if mode != "clamav":
        return "skipped"
    try:
        result = _scanner().instream(io.BytesIO(data))
    except Exception as exc:  # noqa: BLE001 - connection, size limit, protocol errors
        logger.error("upload scan unavailable")
        raise api_error(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "scan_unavailable",
            "The upload could not be scanned; try again later",
        ) from exc
    verdict, _signature = (result.get("stream") if result else None) or ("ERROR", None)
    if verdict == "OK":
        return "clean"
    if verdict == "FOUND":
        logger.warning("upload rejected by malware scan")
        raise api_error(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "malware_detected",
            "The file was rejected by the malware scanner",
        )
    logger.error("upload scan returned an error verdict")
    raise api_error(
        status.HTTP_503_SERVICE_UNAVAILABLE,
        "scan_unavailable",
        "The upload could not be scanned; try again later",
    )


async def validated_upload(
    upload: UploadFile, allowed: frozenset[str]
) -> tuple[bytes, FileKind, str, str]:
    """Read, type-check and scan an upload.

    Returns ``(data, kind, safe_filename, scan_result)``.
    """
    data = await read_limited(upload)
    kind = validate_kind(data, allowed)
    safe_name = sanitize_filename(upload.filename, default=f"upload.{kind.extension}")
    # clamd INSTREAM is a blocking socket round-trip: keep it off the loop.
    verdict = await run_in_threadpool(scan, data)
    return data, kind, safe_name, verdict
