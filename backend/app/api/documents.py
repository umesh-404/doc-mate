"""Document routes: upload, list, detail, and verify.

Upload stores the raw file to object storage, creates a Document row with
status=uploaded, and enqueues async ingestion (classify -> extract -> structure
-> chunk -> embed). Reception verifies the proposed clinical items before the
doctor sees the summary (human-in-the-loop, PROJECT.md section 4).
"""

from __future__ import annotations

import re
import uuid
from typing import Annotated
from urllib.parse import quote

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
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.background import BackgroundTask

from app.api._consent import consent_gate
from app.core import uploads
from app.core.errors import api_error
from app.core.scoping import (  # platform: facility scope
    check_patient_access,
    load_scope,
    require_patient_access,
)
from app.core.security import CurrentUser, require_action
from app.core.storage import ObjectNotFound, build_storage_key, open_object, put_object
from app.core.uploads import DOCUMENT_KINDS, validated_upload
from app.db.models import (
    AuditAction,
    ClinicalItem,
    ConsentScope,
    Document,
    DocumentStatus,
    DocumentType,
    Encounter,
    Patient,
    User,
)
from app.db.session import get_db
from app.governance import audited, record_access
from app.opd.review import mark_item_verified  # platform: verification provenance
from app.schemas.document import (
    ClinicalItemRead,
    DocumentDetail,
    DocumentRead,
    VerifyRequest,
)
from app.workers.tasks import enqueue_ingestion

router = APIRouter(prefix="/documents", tags=["documents"])


def _load_items(db: Session, document_id: uuid.UUID) -> list[ClinicalItem]:
    stmt = (
        select(ClinicalItem)
        .where(ClinicalItem.source_document_id == document_id)
        .order_by(ClinicalItem.created_at.asc())
    )
    return list(db.execute(stmt).scalars().all())


def _detail(db: Session, document: Document) -> DocumentDetail:
    items = _load_items(db, document.id)
    return DocumentDetail(
        id=document.id,
        patient_id=document.patient_id,
        doc_type=document.doc_type,
        filename=document.filename,
        status=document.status,
        confidence=document.confidence,
        created_at=document.created_at,
        extracted_text=document.extracted_text,
        error=document.error_reason,
        items=[ClinicalItemRead.from_orm_item(it) for it in items],
        processing_attempts=document.processing_attempts or 0,  # platform
        processed_at=document.processed_at,  # platform
    )


def _store_document(
    db: Session,
    user: User,
    *,
    patient_id: uuid.UUID,
    encounter_id: uuid.UUID | None,
    doc_type: DocumentType,
    data: bytes,
    mime: str,
    filename: str,
) -> Document:
    """Blocking half of the upload (DB + boto3); runs in the threadpool."""
    patient = db.get(Patient, patient_id)
    if patient is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Patient not found"
        )
    check_patient_access(db, load_scope(db, user), patient_id)  # facility scope
    if encounter_id is not None:
        # The encounter must be this patient's. Without the check a document
        # could be filed under another patient's (or another hospital's)
        # encounter, which the FHIR export then references, and an unknown id
        # failed on the foreign key only after the object was stored.
        encounter = db.get(Encounter, encounter_id)
        if encounter is None or encounter.patient_id != patient_id:
            raise api_error(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "invalid_encounter",
                "encounter_id is not an encounter of this patient",
            )
    key = build_storage_key(str(patient_id), filename)
    try:
        put_object(key, data, mime)
    except Exception as exc:  # noqa: BLE001 - any storage failure is a clean 502
        # Never leak object/PHI content into the error; fail loud but clean.
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Object storage upload failed",
        ) from exc

    document = Document(
        patient_id=patient_id,
        encounter_id=encounter_id,
        doc_type=doc_type,
        status=DocumentStatus.uploaded,
        filename=filename,
        # The sniffed type, never the client's claim.
        content_type=mime,
        storage_key=key,
        size_bytes=len(data),
    )
    db.add(document)
    db.flush()
    record_access(
        db,
        actor=user,
        action=AuditAction.upload_document,
        resource_type="document",
        resource_id=document.id,
        patient_id=patient_id,
        outcome=201,
    )
    # Durable job, deferred in the same transaction as the document row.
    enqueue_ingestion(db, document.id)
    db.commit()
    db.refresh(document)
    return document


@router.post(
    "",
    response_model=DocumentRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=[require_action("document.upload")],
)
async def upload_document(
    db: Annotated[Session, Depends(get_db)],
    user: CurrentUser,
    patient_id: Annotated[uuid.UUID, Form()],
    file: Annotated[UploadFile, File()],
    doc_type: Annotated[DocumentType, Form()] = DocumentType.other,
    encounter_id: Annotated[uuid.UUID | None, Form()] = None,
) -> Document:
    """Upload a clinical document (PDF, JPEG, PNG, WebP, HEIC, DICOM, text).

    The file is size-capped while it is read (MAX_UPLOAD_MB), identified by
    its magic bytes (the client's content type is ignored), given a sanitised
    display name and, when ClamAV is configured, scanned before it is stored.
    """
    data, kind, safe_name, _scan = await validated_upload(file, DOCUMENT_KINDS)
    document = await run_in_threadpool(
        _store_document,
        db,
        user,
        patient_id=patient_id,
        encounter_id=encounter_id,
        doc_type=doc_type,
        data=data,
        mime=kind.mime,
        filename=safe_name,
    )
    return document


@router.get(
    "",
    response_model=list[DocumentRead],
    dependencies=[
        require_action("document.list"),
        Depends(require_patient_access()),  # facility scope
        audited(AuditAction.list_documents, resource_type="document_list"),
    ],
)
def list_documents(
    request: Request,
    patient_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
) -> list[Document]:
    # patient_id is a query parameter here; name it for the audit row.
    request.state.audit_patient_id = patient_id
    stmt = (
        select(Document)
        .where(Document.patient_id == patient_id)
        .order_by(Document.created_at.desc())
    )
    return list(db.execute(stmt).scalars().all())


@router.get(
    "/{document_id}",
    response_model=DocumentDetail,
    dependencies=[
        require_action("document.read"),
        Depends(require_patient_access(document_param="document_id")),  # facility scope
        # Patient is resolved from the document (this route is only indirectly
        # patient-scoped); evaluated before the access is logged.
        Depends(
            consent_gate(
                AuditAction.view_document,
                scope=ConsentScope.documents_only,
                document_param="document_id",
            )
        ),
        audited(
            AuditAction.view_document,
            resource_type="document",
            resource_param="document_id",
        ),
    ],
)
def get_document(
    request: Request,
    document_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
) -> DocumentDetail:
    document = db.get(Document, document_id)
    if document is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Document not found"
        )
    request.state.audit_patient_id = document.patient_id
    return _detail(db, document)


@router.post(
    "/{document_id}/verify",
    response_model=DocumentDetail,
    dependencies=[
        require_action("document.verify"),
        audited(
            AuditAction.verify_items,
            resource_type="document",
            resource_param="document_id",
        ),
    ],
)
def verify_document(
    request: Request,
    document_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    user: CurrentUser,
    payload: VerifyRequest | None = None,
) -> DocumentDetail:
    document = db.get(Document, document_id)
    if document is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Document not found"
        )
    request.state.audit_patient_id = document.patient_id
    check_patient_access(db, load_scope(db, user), document.patient_id)  # platform
    if document.status not in (DocumentStatus.extracted, DocumentStatus.verified):  # platform
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "document_not_ready", "message": "Document is not extracted yet"},
        )

    items = _load_items(db, document_id)
    target_ids = set(payload.item_ids) if payload and payload.item_ids else None
    for item in items:
        if target_ids is None or item.id in target_ids:
            mark_item_verified(item, user)  # platform: verified_by / verified_at
            db.add(item)

    document.status = DocumentStatus.verified
    db.add(document)
    # Audited in the same transaction as the verification itself.
    record_access(
        db,
        actor=user,
        action=AuditAction.verify_items,
        resource_type="document",
        resource_id=document.id,
        patient_id=document.patient_id,
    )
    db.commit()
    db.refresh(document)
    return _detail(db, document)


#: Content types a stored document may be served inline as (the sniffed
#: upload types). Anything else is served as an opaque download.
INLINE_TYPES = frozenset(
    k.mime
    for k in (uploads.PDF, uploads.JPEG, uploads.PNG, uploads.WEBP, uploads.HEIC, uploads.TEXT)
)
_UNSAFE_FILENAME = re.compile(r"[^A-Za-z0-9._ -]+")


def content_disposition(filename: str | None, *, inline: bool = True) -> str:
    """``inline; filename="<ascii>"; filename*=UTF-8''<encoded>`` (RFC 6266).

    The quoted ``filename`` is reduced to safe ASCII (no quotes, backslashes or
    control characters, so the header cannot be split); ``filename*`` carries
    the stored name percent-encoded for clients that understand it.
    """
    name = (filename or "").strip() or "document"
    ascii_name = _UNSAFE_FILENAME.sub("_", name).strip(" .") or "document"
    kind = "inline" if inline else "attachment"
    return f"{kind}; filename=\"{ascii_name[:120]}\"; filename*=UTF-8''{quote(name[:120], safe='')}"


@router.get(
    "/{document_id}/file",
    response_class=StreamingResponse,
    responses={200: {"content": {"application/pdf": {}, "image/*": {}}}},
    dependencies=[
        require_action("document.read"),
        Depends(require_patient_access(document_param="document_id")),  # facility scope
        Depends(
            consent_gate(
                AuditAction.view_document,
                scope=ConsentScope.documents_only,
                document_param="document_id",
            )
        ),
        audited(
            AuditAction.view_document,
            resource_type="document_file",
            resource_param="document_id",
        ),
    ],
)
def get_document_file(
    request: Request,
    document_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
) -> StreamingResponse:
    """Stream the original uploaded file.

    A sync route, so FastAPI runs it (and the blocking S3 GET) in the
    threadpool. The object body is never read into memory: Starlette iterates
    the sync chunk generator in the threadpool as it sends. The audit row is
    committed before the first byte is sent.
    """
    document = db.get(Document, document_id)
    if document is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "document_not_found", "message": "Document not found"},
        )
    request.state.audit_patient_id = document.patient_id
    if not document.storage_key:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "document_file_missing", "message": "No stored file for this document"},
        )
    try:
        stream = open_object(document.storage_key)
    except ObjectNotFound as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "document_file_missing", "message": "No stored file for this document"},
        ) from exc
    except Exception as exc:  # noqa: BLE001 - any storage failure is a clean 502, never a leak
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail={"code": "storage_unavailable", "message": "Object storage read failed"},
        ) from exc

    media_type = document.content_type if document.content_type in INLINE_TYPES else None
    headers = {
        "Content-Disposition": content_disposition(document.filename, inline=media_type is not None),
        "Cache-Control": "no-store",
        "X-Content-Type-Options": "nosniff",
    }
    if stream.content_length is not None:
        headers["Content-Length"] = str(stream.content_length)
    return StreamingResponse(
        stream.chunks(),
        media_type=media_type or "application/octet-stream",
        headers=headers,
        # Backstop: release the S3 connection even if the client disconnects
        # before the generator finishes (closing twice is harmless).
        background=BackgroundTask(stream.close),
    )
