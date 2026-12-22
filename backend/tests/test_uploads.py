"""Upload validation: size caps (streaming), magic-byte allow-list, filename
sanitisation, and the ClamAV INSTREAM scan (against a fake clamd)."""

from __future__ import annotations

import socket
import struct
import threading
import uuid

import pytest
from sqlalchemy import select

from app.core import uploads
from app.db.models import Document, Patient
from tests.conftest import bearer_for

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
PDF = b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n1 0 obj\n"
JPEG = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00" + b"\x00" * 32
WEBP = b"RIFF\x24\x00\x00\x00WEBPVP8 " + b"\x00" * 32
HEIC = b"\x00\x00\x00\x18ftypheic\x00\x00\x00\x00mif1heic" + b"\x00" * 16
DICOM = b"\x00" * 128 + b"DICM" + b"\x02\x00\x00\x00"
WAV = b"RIFF\x24\x00\x00\x00WAVEfmt " + b"\x00" * 32
OGG = b"OggS\x00\x02" + b"\x00" * 32
WEBM = b"\x1a\x45\xdf\xa3\x9f\x42\x86\x81\x01" + b"\x00" * 16
MP3 = b"ID3\x04\x00\x00" + b"\x00" * 32
M4A = b"\x00\x00\x00\x20ftypM4A \x00\x00\x00\x00" + b"\x00" * 16
TEXT = "Rx: Tab Metformin 500 mg BD\n".encode()
EXE = b"MZ\x90\x00\x03\x00\x00\x00" + b"\x00" * 64
ELF = b"\x7fELF\x02\x01\x01" + b"\x00" * 32
HTML_POLYGLOT = b"\x00<script>alert(1)</script>"


@pytest.mark.parametrize(
    "data,kind",
    [
        (PNG, "png"), (PDF, "pdf"), (JPEG, "jpeg"), (WEBP, "webp"), (HEIC, "heic"),
        (DICOM, "dicom"), (WAV, "wav"), (OGG, "ogg"), (WEBM, "webm"), (MP3, "mp3"),
        (M4A, "m4a"), (TEXT, "text"),
    ],
)
def test_sniff_recognises_allowed_types(data, kind):
    assert uploads.sniff(data).kind == kind


@pytest.mark.parametrize("data", [EXE, ELF, HTML_POLYGLOT, b"\x00\x01\x02\x03"])
def test_sniff_rejects_executables_and_binary_junk(data):
    sniffed = uploads.sniff(data)
    assert sniffed is None or sniffed.kind not in uploads.DOCUMENT_KINDS | uploads.AUDIO_KINDS


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("../../etc/passwd", "passwd"),
        ("C:\\Users\\x\\report.pdf", "report.pdf"),
        ("<img src=x onerror=alert(1)>.png", "img_src_x_onerror_alert(1)_.png"),
        ("rx\x00\x1b[31m.jpg", "rx_31m.jpg"),
        ("", "upload"),
        ("....", "upload"),
    ],
)
def test_sanitize_filename(raw, expected):
    assert uploads.sanitize_filename(raw) == expected


def test_sanitize_filename_caps_length():
    name = uploads.sanitize_filename("a" * 400 + ".pdf")
    assert len(name) <= 120 and name.endswith(".pdf")


# ---------------------------------------------------------------------------
# Through the API
# ---------------------------------------------------------------------------
@pytest.fixture()
def patient(db):
    p = Patient(full_name="Upload Patient")
    db.add(p)
    db.commit()
    db.refresh(p)
    return p


@pytest.fixture()
def stored(monkeypatch):
    """Capture object-store writes and skip ingestion."""
    from app.api import documents

    writes: list[tuple[str, bytes, str]] = []
    monkeypatch.setattr(documents, "put_object", lambda key, data, mime: writes.append((key, data, mime)))
    monkeypatch.setattr(documents, "enqueue_ingestion", lambda bg, doc_id: None)
    return writes


def _upload(client, user, patient, data, name="file.bin", content_type="application/octet-stream"):
    return client.post(
        "/documents",
        data={"patient_id": str(patient.id), "doc_type": "other"},
        files={"file": (name, data, content_type)},
        headers=bearer_for(user),
    )


def test_upload_stores_sniffed_type_not_client_claim(client, make_user, patient, stored, db):
    reception = make_user("reception")
    resp = _upload(client, reception, patient, PNG, name="../../scan<1>.png", content_type="application/pdf")
    assert resp.status_code == 201, resp.text
    doc = db.execute(select(Document).where(Document.id == uuid.UUID(resp.json()["id"]))).scalar_one()
    assert doc.content_type == "image/png"
    assert doc.filename == "scan_1_.png"
    assert stored[0][2] == "image/png"


def test_upload_rejects_disallowed_type(client, make_user, patient, stored):
    resp = _upload(client, make_user("reception"), patient, EXE, name="report.pdf", content_type="application/pdf")
    assert resp.status_code == 415
    assert resp.json()["detail"]["code"] == "unsupported_file_type"
    assert stored == []


def test_upload_rejects_empty_file(client, make_user, patient, stored):
    resp = _upload(client, make_user("reception"), patient, b"", name="x.png")
    assert resp.status_code == 400


def test_upload_size_cap_is_enforced(client, make_user, patient, stored, monkeypatch, security_settings):
    monkeypatch.setattr(security_settings, "max_upload_mb", 1)
    big = PDF + b"0" * (1024 * 1024 + 10)
    resp = _upload(client, make_user("reception"), patient, big, name="big.pdf")
    assert resp.status_code == 413
    assert resp.json()["detail"]["code"] == "file_too_large"
    assert stored == []


def test_body_limit_middleware_refuses_before_parsing(client, make_user, patient, stored, monkeypatch, security_settings):
    monkeypatch.setattr(security_settings, "max_upload_mb", 1)
    huge = PDF + b"0" * (3 * 1024 * 1024)
    resp = _upload(client, make_user("reception"), patient, huge, name="huge.pdf")
    assert resp.status_code == 413
    assert resp.json()["detail"]["code"] == "request_too_large"


def test_non_upload_routes_have_a_small_body_cap(client, make_user, monkeypatch, security_settings):
    monkeypatch.setattr(security_settings, "max_request_mb", 1)
    resp = client.post(
        "/patients",
        content=b"{" + b" " * (2 * 1024 * 1024) + b"}",
        headers={**bearer_for(make_user("reception")), "content-type": "application/json"},
    )
    assert resp.status_code == 413


def test_read_limited_streams_in_chunks():
    import asyncio
    import io

    from fastapi import UploadFile, HTTPException

    upload = UploadFile(file=io.BytesIO(b"x" * (3 * uploads.CHUNK_SIZE)), filename="a")
    with pytest.raises(HTTPException) as info:
        asyncio.run(uploads.read_limited(upload, max_bytes=uploads.CHUNK_SIZE * 2))
    assert info.value.status_code == 413


def test_voice_rejects_non_audio(client, make_user, stored):
    resp = client.post(
        "/voice/transcribe",
        files={"audio": ("note.wav", PDF, "audio/wav")},
        headers=bearer_for(make_user("reception")),
    )
    assert resp.status_code == 415


def test_voice_accepts_audio(client, make_user):
    resp = client.post(
        "/voice/transcribe",
        files={"audio": ("note.webm", WEBM, "audio/webm")},
        headers=bearer_for(make_user("reception")),
    )
    assert resp.status_code == 200
    assert resp.json()["stub"] is True


def test_voice_stub_is_refused_when_stubs_disallowed(client, make_user, monkeypatch, security_settings):
    monkeypatch.setattr(security_settings, "allow_stub", False)
    resp = client.post(
        "/voice/transcribe",
        files={"audio": ("note.webm", WEBM, "audio/webm")},
        headers=bearer_for(make_user("reception")),
    )
    assert resp.status_code == 503
    assert resp.json()["detail"]["code"] == "transcription_unavailable"


# ---------------------------------------------------------------------------
# ClamAV (fake clamd speaking the INSTREAM protocol)
# ---------------------------------------------------------------------------
class FakeClamd:
    EICAR_MARKER = b"EICAR-STANDARD-ANTIVIRUS-TEST-FILE"

    def __init__(self, mode: str = "scan"):
        self.mode = mode
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(5)
        self.port = self.sock.getsockname()[1]
        self.scanned: list[bytes] = []
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def _serve(self):
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            with conn:
                f = conn.makefile("rb")
                command = f.readline()
                if b"INSTREAM" not in command:
                    continue
                data = b""
                while True:
                    size = struct.unpack("!L", f.read(4))[0]
                    if not size:
                        break
                    data += f.read(size)
                self.scanned.append(data)
                if self.mode == "error":
                    conn.sendall(b"INSTREAM size limit exceeded. ERROR\n")
                elif self.EICAR_MARKER in data:
                    conn.sendall(b"stream: Win.Test.EICAR_HDB-1 FOUND\n")
                else:
                    conn.sendall(b"stream: OK\n")

    def close(self):
        self.sock.close()


@pytest.fixture()
def clamd(monkeypatch, security_settings):
    server = FakeClamd()
    monkeypatch.setattr(security_settings, "clamav_host", "127.0.0.1")
    monkeypatch.setattr(security_settings, "clamav_port", server.port)
    yield server
    server.close()


def test_clean_upload_passes_scan(client, make_user, patient, stored, clamd):
    resp = _upload(client, make_user("reception"), patient, PDF, name="ok.pdf")
    assert resp.status_code == 201
    assert clamd.scanned == [PDF]


def test_infected_upload_is_rejected(client, make_user, patient, stored, clamd):
    eicar_pdf = PDF + FakeClamd.EICAR_MARKER
    resp = _upload(client, make_user("reception"), patient, eicar_pdf, name="bad.pdf")
    assert resp.status_code == 422
    assert resp.json()["detail"]["code"] == "malware_detected"
    assert stored == []


def test_scanner_error_fails_closed(client, make_user, patient, stored, clamd):
    clamd.mode = "error"
    resp = _upload(client, make_user("reception"), patient, PDF, name="x.pdf")
    assert resp.status_code == 503
    assert stored == []


def test_unreachable_scanner_fails_closed(client, make_user, patient, stored, monkeypatch, security_settings):
    monkeypatch.setattr(security_settings, "clamav_host", "127.0.0.1")
    monkeypatch.setattr(security_settings, "clamav_port", 1)  # nothing listens
    monkeypatch.setattr(security_settings, "clamav_timeout_seconds", 1.0)
    resp = _upload(client, make_user("reception"), patient, PDF, name="x.pdf")
    assert resp.status_code == 503
    assert stored == []


def test_upload_scan_off_skips_scanning(monkeypatch, security_settings):
    monkeypatch.setattr(security_settings, "clamav_host", "127.0.0.1")
    monkeypatch.setattr(security_settings, "upload_scan", "off")
    assert uploads.scan(PDF) == "skipped"
