"""Consultation-scribe routes (contract v3).

Closes Doc-mate's loop: everything else covers what happened *before* the
consultation; these routes capture the consultation itself, draft a note from
it, and — only once a doctor verifies — fold it into the record that feeds the
next visit's snapshot.

    POST /patients/{patient_id}/consult   (multipart: audio?, text?, language?)
    GET  /patients/{patient_id}/consult
    GET  /consult/{note_id}
    POST /consult/{note_id}/verify

Processing is **inline**: the POST transcribes and drafts before responding, so
a successful capture comes back already ``drafted`` (no polling). It falls to
``failed`` with a content-free reason if drafting could not complete.
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Request,
    UploadFile,
    status,
)
from fastapi.concurrency import run_in_threadpool
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.consult import pipeline
from app.core import ratelimit
from app.core.scoping import require_patient_access  # platform: facility scope
from app.core.security import CurrentUser, require_action
from app.core.uploads import AUDIO_KINDS, validated_upload
from app.db.models import AuditAction, ConsultNote, ConsultNoteStatus, Patient, User
from app.db.session import get_db
from app.governance import audited
from app.schemas.consult import (
    ConsultNoteDetail,
    ConsultNoteRead,
    ConsultVerifyRequest,
)

router = APIRouter(tags=["consult"])


def _detail(note: ConsultNote) -> ConsultNoteDetail:
    payload = pipeline.note_payload(note)
    return ConsultNoteDetail(
        id=note.id,
        patient_id=note.patient_id,
        encounter_id=note.encounter_id,
        status=note.status,
        language=note.language,
        confidence=note.confidence,
        created_at=note.created_at,
        transcript=note.transcript,
        error=note.error_reason,
        sections=payload["sections"],
        proposed_items=payload["proposed_items"],
    )


def _get_note(db: Session, note_id: uuid.UUID) -> ConsultNote:
    note = db.get(ConsultNote, note_id)
    if note is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Consult note not found"
        )
    return note


def _capture_sync(
    db: Session,
    user: User,
    patient_id: uuid.UUID,
    audio_bytes: bytes,
    audio_filename: str | None,
    text: str | None,
    language: str | None,
) -> ConsultNote:
    """Blocking half of capture (DB, object storage, transcription, drafting).

    Runs in the threadpool so a slow transcription never stalls the event loop.
    """
    patient = db.get(Patient, patient_id)
    if patient is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Patient not found"
        )
    note = pipeline.create_note(
        db,
        patient_id=patient_id,
        author_user_id=user.id,
        language=(language or patient.preferred_language or "en"),
    )
    if audio_bytes:
        # Best-effort archive; a storage outage must not lose the note.
        note.audio_key = pipeline.store_audio(note, audio_bytes, audio_filename)
    return pipeline.process_note(
        db,
        note,
        audio=audio_bytes or None,
        audio_filename=audio_filename,
        text=text,
        actor=user,  # audit row commits with the drafted note
    )


@router.post(
    "/patients/{patient_id}/consult",
    response_model=ConsultNoteRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=[
        require_action("consult.capture"),
        Depends(require_patient_access()),  # facility scope
        ratelimit.rate_limit("llm", "rate_limit_llm", per="user"),
        audited(AuditAction.capture_consult, resource_type="consult_note"),
    ],
)
async def capture_consult(
    request: Request,
    patient_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    user: CurrentUser,
    audio: Annotated[UploadFile | None, File()] = None,
    text: Annotated[str | None, Form(max_length=20000)] = None,
    language: Annotated[str | None, Form(max_length=16)] = None,
) -> ConsultNoteRead:
    """Capture a consultation and return the drafted note.

    Supply spoken audio, typed text, or both (text wins). The note is
    transcribed and structured inline, so the response status is ``drafted`` on
    success and ``failed`` — with a reason — when it could not be drafted.
    Audio is size-capped and must be a recognised audio format.
    """
    audio_bytes = b""
    audio_name: str | None = None
    if audio is not None:
        audio_bytes, _kind, audio_name, _scan = await validated_upload(audio, AUDIO_KINDS)
    if not audio_bytes and not (text or "").strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Provide consultation audio or text",
        )
    note = await run_in_threadpool(
        _capture_sync, db, user, patient_id, audio_bytes, audio_name, text, language
    )
    request.state.audit_resource_id = note.id
    return ConsultNoteRead.model_validate(note)


@router.get(
    "/patients/{patient_id}/consult",
    response_model=list[ConsultNoteRead],
    dependencies=[
        require_action("consult.read"),
        Depends(require_patient_access()),  # facility scope
        audited(AuditAction.view_consult_note, resource_type="consult_note_list"),
    ],
)
def list_consult_notes(
    patient_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
) -> list[ConsultNote]:
    """All consultation notes for a patient, most recent first."""
    stmt = (
        select(ConsultNote)
        .where(ConsultNote.patient_id == patient_id)
        .order_by(ConsultNote.created_at.desc())
    )
    return list(db.execute(stmt).scalars().all())


@router.get(
    "/consult/{note_id}",
    response_model=ConsultNoteDetail,
    dependencies=[
        require_action("consult.read"),
        Depends(require_patient_access(via_model=ConsultNote, via_param="note_id")),  # facility scope
        audited(
            AuditAction.view_consult_note,
            resource_type="consult_note",
            resource_param="note_id",
        ),
    ],
)
def get_consult_note(
    request: Request,
    note_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
) -> ConsultNoteDetail:
    note = _get_note(db, note_id)
    request.state.audit_patient_id = note.patient_id
    return _detail(note)


@router.post(
    "/consult/{note_id}/verify",
    response_model=ConsultNoteDetail,
    dependencies=[
        require_action("consult.verify"),
        Depends(require_patient_access(via_model=ConsultNote, via_param="note_id")),  # facility scope
        audited(
            AuditAction.verify_consult,
            resource_type="consult_note",
            resource_param="note_id",
        ),
    ],
)
def verify_consult_note(
    request: Request,
    note_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    user: CurrentUser,
    payload: ConsultVerifyRequest | None = None,
) -> ConsultNoteDetail:
    """The human-in-the-loop gate.

    Marks the note ``verified`` and writes the accepted proposed items into the
    record as real ``ClinicalItem`` rows (``verified=True``), cited to a
    consultation Document. Nothing from a consultation reaches the patient's
    record by any other path.
    """
    note = _get_note(db, note_id)
    request.state.audit_patient_id = note.patient_id
    if note.status == ConsultNoteStatus.failed:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Consult note failed to draft and cannot be verified",
        )

    note = pipeline.verify_note(
        db,
        note,
        item_indexes=payload.item_indexes if payload else None,
        edits=payload.edits if payload else None,
        actor=user,  # audit row commits with the accepted items
    )
    return _detail(note)
