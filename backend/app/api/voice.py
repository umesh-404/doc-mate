"""Voice routes: transcribe spoken intake notes.

Reception can dictate a patient's complaint/history instead of typing. The audio
is transcribed on-device (faster-whisper) when available, otherwise a
deterministic offline stub so the flow always works. No audio or PHI is logged.

Contract v2:
  POST /voice/transcribe (multipart: audio, optional lang)
    -> {text, lang, confidence, stub}
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, File, Form, HTTPException, UploadFile, status
from fastapi.concurrency import run_in_threadpool

from app.core import ratelimit
from app.core.security import require_action
from app.core.uploads import AUDIO_KINDS, validated_upload
from app.db.models import AuditAction
from app.governance import audited
from app.voice import StubNotAllowedError
from app.voice import transcribe as run_transcribe

router = APIRouter(prefix="/voice", tags=["voice"])


@router.post(
    "/transcribe",
    dependencies=[
        require_action("voice.transcribe"),
        ratelimit.rate_limit("llm", "rate_limit_llm", per="user"),
        audited(AuditAction.transcribe_audio, resource_type="voice"),
    ],
)
async def transcribe_audio(
    audio: Annotated[UploadFile, File()],
    lang: Annotated[str | None, Form(max_length=16)] = None,
) -> dict:
    """Transcribe an uploaded intake-audio clip.

    Returns ``{text, lang, confidence, stub}``. ``stub`` is True when the
    deterministic offline fallback produced the text (no model available).
    """
    data, _kind, safe_name, _scan = await validated_upload(audio, AUDIO_KINDS)
    try:
        # CPU-bound (faster-whisper): off the event loop.
        return await run_in_threadpool(run_transcribe, data, filename=safe_name, lang=lang)
    except StubNotAllowedError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "transcription_unavailable",
                "message": "Speech-to-text is not available on this server",
            },
        ) from exc
