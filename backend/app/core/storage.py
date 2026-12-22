"""S3-compatible object storage client (MinIO locally, R2/S3 in cloud).

The boto3 client is created lazily so importing this module never opens a
network connection. Raw uploaded files live here; only their storage keys are
persisted in the database.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

import boto3
from botocore.client import Config
from botocore.exceptions import ClientError

from app.core.config import settings

_client = None


def get_s3_client():
    """Return a lazily-created S3 client."""
    global _client
    if _client is None:
        _client = boto3.client(
            "s3",
            endpoint_url=settings.s3_endpoint,
            aws_access_key_id=settings.s3_access_key,
            aws_secret_access_key=settings.s3_secret_key,
            region_name=settings.s3_region,
            config=Config(signature_version="s3v4"),
        )
    return _client


def build_storage_key(patient_id: str, filename: str | None) -> str:
    """Build a collision-resistant object key for an uploaded file."""
    suffix = ""
    if filename and "." in filename:
        suffix = "." + filename.rsplit(".", 1)[1].lower()
    return f"patients/{patient_id}/{uuid.uuid4().hex}{suffix}"


def put_object(key: str, body: bytes, content_type: str | None = None) -> None:
    """Upload bytes to the configured bucket under ``key``."""
    extra = {"ContentType": content_type} if content_type else {}
    get_s3_client().put_object(
        Bucket=settings.s3_bucket, Key=key, Body=body, **extra
    )


def get_object(key: str) -> bytes:
    """Download and return the raw bytes stored under ``key``."""
    response = get_s3_client().get_object(Bucket=settings.s3_bucket, Key=key)
    return response["Body"].read()


#: Bytes per chunk when streaming an object to a client.
STREAM_CHUNK_BYTES = 64 * 1024

#: S3 error codes that mean "no such object".
_MISSING_CODES = frozenset({"NoSuchKey", "404", "NotFound"})


class ObjectNotFound(LookupError):
    """The key does not exist in the bucket."""


@dataclass
class ObjectStream:
    """An open object body; iterate it for chunks, always close it."""

    body: Any  # botocore.response.StreamingBody
    content_length: int | None

    def chunks(self, chunk_size: int = STREAM_CHUNK_BYTES) -> Iterator[bytes]:
        """Yield the object in ``chunk_size`` pieces, closing the body at the end
        (or when the consumer stops early)."""
        try:
            yield from self.body.iter_chunks(chunk_size)
        finally:
            self.close()

    def close(self) -> None:
        self.body.close()


def open_object(key: str) -> ObjectStream:
    """Start a GET for ``key`` without reading the body into memory.

    Raises :class:`ObjectNotFound` for a missing key; other storage errors
    propagate (callers answer 502).
    """
    try:
        response = get_s3_client().get_object(Bucket=settings.s3_bucket, Key=key)
    except ClientError as exc:
        code = str(exc.response.get("Error", {}).get("Code", ""))
        if code in _MISSING_CODES:
            raise ObjectNotFound(key) from exc
        raise
    length = response.get("ContentLength")
    return ObjectStream(body=response["Body"], content_length=int(length) if length is not None else None)


def delete_object(key: str) -> None:
    """Delete ``key`` from the bucket. A key that is already gone is fine.

    A "no such key" error is swallowed, so the purge is idempotent. On a
    versioning-enabled bucket S3 only adds a delete marker (AWS S3 user
    guide, "Working with delete markers"): the bucket needs a lifecycle rule
    with NoncurrentVersionExpiration for the bytes to go (docs/COMPLIANCE.md).
    """
    try:
        get_s3_client().delete_object(Bucket=settings.s3_bucket, Key=key)
    except ClientError as exc:
        code = str(exc.response.get("Error", {}).get("Code", ""))
        if code in _MISSING_CODES:
            return
        raise
