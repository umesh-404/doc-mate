"""AI layer: residency guard, Vertex extraction, second OCR engine, formulary,
value parsing, fail-closed behaviour, faithfulness, completeness, Sarvam
speech and translation, Langfuse redaction, embeddings and re-embedding.

Provider HTTP is mocked at the transport level with respx, using the response
shapes the providers document: Vertex ``generateContent`` (``candidates[].
content.parts[].text``) and ``predict`` (``predictions[].embeddings.values``),
and Sarvam's Doc AI, speech-to-text and translate replies (as defined in the
official ``sarvamai`` SDK). Only Google token minting is patched out.
"""

from __future__ import annotations

import json
import time
import uuid

import httpx
import pytest
import respx

from app.core.config import ProductionConfigError, Settings, assert_safe_for_environment, settings
from app.llm.residency import residency_problems

VERTEX = "https://asia-south1-aiplatform.googleapis.com/v1/projects/test-proj/locations/asia-south1/publishers/google/models"
SARVAM = "https://api.sarvam.ai"


def gemini_reply(obj: dict) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "candidates": [
                {"content": {"role": "model", "parts": [{"text": json.dumps(obj)}]}, "finishReason": "STOP"}
            ],
            "usageMetadata": {"promptTokenCount": 10, "candidatesTokenCount": 5, "totalTokenCount": 15},
            "modelVersion": "gemini-3.5-flash",
        },
    )


@pytest.fixture()
def vertex(monkeypatch):
    """Real mode against a mocked Vertex AI in asia-south1."""
    from litellm.llms.vertex_ai.vertex_llm_base import VertexBase

    monkeypatch.setattr(settings, "llm_provider", "vertex_ai")
    monkeypatch.setattr(settings, "vertex_project", "test-proj")
    monkeypatch.setattr(settings, "vertex_location", "asia-south1")
    monkeypatch.setattr(settings, "vertex_use_adc", True)
    monkeypatch.setattr(settings, "llm_max_retries", 0)
    monkeypatch.setattr(settings, "sarvam_vision_enabled", False)
    monkeypatch.setattr(settings, "faithfulness_mode", "auto")
    monkeypatch.setattr(
        VertexBase, "_ensure_access_token", lambda self, credentials, project_id, custom_llm_provider: ("t", "test-proj")
    )
    with respx.mock(assert_all_called=False) as router:
        yield router


@pytest.fixture()
def sarvam_key(monkeypatch):
    monkeypatch.setenv("SARVAM_API_KEY", "test-sarvam-key")
    monkeypatch.setattr(settings, "sarvam_vision_poll_seconds", 0.0)
    monkeypatch.setattr(time, "sleep", lambda s: None)


ITEM = {
    "kind": "observation",
    "label": "HbA1c",
    "value": "8.1",
    "unit": "%",
    "date": "2026-11-01",
    "reference_range_text": "4.0 - 5.6",
    "report_flag": "H",
    "confidence": 0.92,
    "page": 1,
    "bbox": [0.1, 0.2, 0.4, 0.25],
    "quote": "HbA1c 8.1 % 4.0 - 5.6 H",
}


# ---------------------------------------------------------------------------
# Residency guard
# ---------------------------------------------------------------------------
def _cfg(**kw) -> Settings:
    return Settings(_env_file=None, **kw)


def test_residency_allows_vertex_in_mumbai():
    cfg = _cfg(llm_provider="vertex_ai", vertex_project="p", vertex_use_adc=True)
    assert residency_problems(cfg) == []


@pytest.mark.parametrize(
    "overrides,needle",
    [
        ({"llm_provider": "gemini"}, "no India data-residency"),
        ({"llm_provider": "openai"}, "no India data-residency"),
        ({"llm_provider": "vertex_ai", "vertex_location": "global"}, "VERTEX_LOCATION"),
        ({"llm_provider": "vertex_ai", "vertex_location": "us-central1"}, "VERTEX_LOCATION"),
        ({"llm_provider": "vertex_ai", "vertex_location": "asia-south2"}, "VERTEX_LOCATION"),
        ({"llm_provider": "vertex_ai", "llm_model_multimodal": "gemini/gemini-3.5-flash"}, "LLM_MODEL_MULTIMODAL"),
        (
            {"llm_provider": "vertex_ai", "llm_api_base": "https://generativelanguage.googleapis.com"},
            "LLM_API_BASE",
        ),
        ({"llm_provider": "ollama", "llm_api_base": "https://ollama.example.com"}, "LLM_API_BASE"),
        ({"llm_provider": "ollama"}, "LLM_API_BASE"),
        ({"sarvam_vision_enabled": True, "sarvam_base_url": "https://sarvam.example.com"}, "SARVAM_BASE_URL"),
        ({"langfuse_public_key": "pk", "langfuse_secret_key": "sk"}, "LANGFUSE_HOST"),
        (
            {"langfuse_public_key": "pk", "langfuse_secret_key": "sk", "langfuse_host": "https://cloud.langfuse.com"},
            "LANGFUSE_HOST",
        ),
    ],
)
def test_residency_refuses_endpoints_outside_india(overrides, needle):
    cfg = _cfg(**{"vertex_project": "p", "vertex_use_adc": True, **overrides})
    problems = residency_problems(cfg)
    assert any(needle in p for p in problems), problems


def test_residency_allows_self_hosted_and_declared_hosts():
    assert residency_problems(_cfg(llm_provider="ollama", llm_api_base="http://ollama:11434")) == []
    assert residency_problems(_cfg(llm_provider="vllm", llm_api_base="http://10.0.0.5:8000/v1")) == []
    cfg = _cfg(
        llm_provider="vllm",
        llm_api_base="https://gpu.state-dc.example.in/v1",
        residency_extra_hosts="gpu.state-dc.example.in",
        langfuse_public_key="pk",
        langfuse_secret_key="sk",
        langfuse_host="http://langfuse:3000",
    )
    assert residency_problems(cfg) == []


def test_residency_none_disables_the_check():
    assert residency_problems(_cfg(llm_provider="gemini", data_residency="none")) == []


def test_residency_catches_litellm_silent_region_reroute(monkeypatch):
    import litellm

    monkeypatch.setitem(
        litellm.model_cost,
        "vertex_ai/gemini-3.5-flash",
        {**litellm.model_cost.get("vertex_ai/gemini-3.5-flash", {}), "supported_regions": ["us-central1"]},
    )
    cfg = _cfg(llm_provider="vertex_ai", vertex_project="p", vertex_use_adc=True)
    assert any("would route" in p for p in residency_problems(cfg))


def test_startup_refuses_non_residency_config_in_any_environment():
    with pytest.raises(ProductionConfigError, match="DATA_RESIDENCY=india"):
        assert_safe_for_environment(_cfg(environment="local", llm_provider="gemini"))


def test_sarvam_calls_are_checked_at_runtime(monkeypatch, sarvam_key):
    from app.llm import sarvam
    from app.llm.residency import ResidencyError

    monkeypatch.setattr(settings, "sarvam_base_url", "https://sarvam.example.com")
    with pytest.raises(ResidencyError):
        sarvam.translate("Fever for 3 days", "hi")


# ---------------------------------------------------------------------------
# Value parsing, units, ranges, flags
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "value,expected",
    [
        ("7.8", 7.8),
        ("142 mg/dL", 142.0),
        ("< 5", 5.0),
        ("1,50,000", 150000.0),
        ("12/06/2024", None),
        ("2024-06-12", None),
        ("12-Jun-2024", None),
        ("12 Jun 24", None),
        ("Jun 12, 2024", None),
        ("10:30", None),
        ("1-0-1", None),
        ("120/80", None),
        ("4-6", None),
        ("positive", None),
        ("", None),
        (None, None),
    ],
)
def test_value_num_never_parses_dates_or_patterns(value, expected):
    from app.ingestion.postprocess import parse_value_num

    assert parse_value_num(value) == expected


def test_a_date_in_the_value_slot_is_moved_not_parsed():
    from app.ingestion.postprocess import shape_item

    out = shape_item(
        {"kind": "observation", "label": "HbA1c", "value": "12/06/2024", "unit": None, "date": None, "data": {}},
        model="m",
    )
    assert out["value"] is None and out["date"] == "12/06/2024"
    assert out["data"]["value_num"] is None
    assert "date_in_value" in out["data"]["review_reasons"]


@pytest.mark.parametrize(
    "unit,expected",
    [("mg/dl", "mg/dL"), ("gm/dl", "g/dL"), ("/cumm", "/µL"), ("lakhs/cumm", "lakh/µL"), ("mmol/l", "mmol/L"), ("weird", "weird")],
)
def test_unit_spelling_is_normalised_without_conversion(unit, expected):
    from app.ingestion.postprocess import normalise_unit

    assert normalise_unit(unit) == expected


def test_reference_range_and_flag_from_report_then_typical():
    from app.ingestion.postprocess import shape_item

    report = shape_item(
        {
            "kind": "observation",
            "label": "Fasting glucose",
            "value": "92",
            "unit": "mg/dl",
            "data": {"raw": {"reference_range_text": "70 - 100", "report_flag": None}},
        },
        model="m",
    )
    assert report["unit"] == "mg/dL"
    assert report["data"]["reference_range"] == {"low": 70.0, "high": 100.0, "text": "70 - 100", "source": "report"}
    assert report["data"]["flag"] == "N"

    printed_flag = shape_item(
        {"kind": "observation", "label": "TSH", "value": "9.2", "data": {"raw": {"report_flag": "High"}}}, model="m"
    )
    assert printed_flag["data"]["flag"] == "H"

    typical = shape_item({"kind": "observation", "label": "HbA1c", "value": "7.9", "unit": "%", "data": {}}, model="m")
    assert typical["data"]["reference_range"]["source"] == "typical"
    assert typical["data"]["flag"] == "H"
    assert typical["data"]["extraction_model"] == "m"
    assert typical["data"]["extraction_version"]


def test_citation_is_clamped_to_the_contract():
    from app.ingestion.postprocess import clean_citation

    assert clean_citation({"page": 0, "bbox": [0.5, 0.5, 0.2, 0.9], "quote": "x" * 500}) == {
        "page": None,
        "bbox": None,
        "quote": "x" * 200,
    }
    assert clean_citation({"page": "2", "bbox": [0, 0.1, 0.5, 0.2]})["bbox"] == [0.0, 0.1, 0.5, 0.2]


# ---------------------------------------------------------------------------
# Formulary
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "label,name,high_alert",
    [
        ("Tab. Metformin 500 mg", "Metformin", False),
        ("Metfromin 500mg", "Metformin", False),  # misspelt
        ("Inj Insulin Glargine 10 units", "Insulin Glargine", True),
        ("Tab Glimepiride 2mg", "Glimepiride", True),
        ("Warfrin 5 mg", "Warfarin", True),
        ("Epinephrine", "Adrenaline", True),  # USAN -> INN
        ("Paracetamol + Ibuprofen", "Paracetamol + Ibuprofen", False),
        ("Tab Morphine 10mg", "Morphine", True),
    ],
)
def test_formulary_matches_generics(label, name, high_alert):
    from app.formulary import match_drug

    match = match_drug(label)
    assert match.matched and match.name == name
    assert match.high_alert is high_alert


def test_unknown_drug_is_flagged_never_guessed():
    from app.ingestion.postprocess import shape_item

    out = shape_item({"kind": "medication", "label": "Tab Xyzzolin 40", "data": {}}, model="m")
    assert out["label"] == "Tab Xyzzolin 40"
    assert out["data"]["formulary"]["matched"] is False
    assert out["data"]["formulary"]["name"] is None
    assert "drug_not_in_formulary" in out["data"]["review_reasons"]


def test_brand_aliases_come_from_the_hospital_file(tmp_path, monkeypatch):
    from app.formulary import match_drug, reset_cache

    path = tmp_path / "aliases.json"
    path.write_text(json.dumps({"aliases": {"Glyco-Brand": "Metformin", "Bad": "Not A Drug"}}))
    monkeypatch.setenv("FORMULARY_ALIASES_PATH", str(path))
    reset_cache()
    try:
        assert match_drug("Tab Glyco-Brand 500").name == "Metformin"
        assert match_drug("Bad").matched is False
    finally:
        monkeypatch.delenv("FORMULARY_ALIASES_PATH")
        reset_cache()


def test_formulary_data_carries_provenance():
    from pathlib import Path

    data = json.loads((Path(__file__).resolve().parents[1] / "app/formulary/data/nlem2022.json").read_text())
    prov = data["_provenance"]
    assert "NLEM 2022" in prov["list"] and prov["official_pdf_sha256"]
    assert prov["count"] == len(data["medicines"]) == 385


# ---------------------------------------------------------------------------
# Vertex extraction
# ---------------------------------------------------------------------------
def test_image_extraction_uses_vertex_in_mumbai_with_a_json_schema(vertex, monkeypatch):
    from app.ingestion.postprocess import shape_items
    from app.llm import service

    monkeypatch.setattr(settings, "vertex_request_type", "dedicated")
    route = vertex.post(f"{VERTEX}/gemini-3.5-flash:generateContent").mock(
        return_value=gemini_reply({"transcription": "HbA1c 8.1 %", "items": [ITEM]})
    )
    result = service.extract_document(b"\x89PNG fake", "image/png", "lab_report", document_id="d1")
    assert route.called
    request = route.calls.last.request
    body = json.loads(request.content)
    assert body["generationConfig"]["response_mime_type"] == "application/json"
    assert body["generationConfig"]["response_json_schema"]["required"] == ["items"]
    assert request.headers["x-vertex-ai-llm-request-type"] == "dedicated"
    parts = body["contents"][0]["parts"]
    assert any("inline_data" in p or "inlineData" in p for p in parts)

    items = shape_items(result["items"], model=result["model"])
    data = items[0]["data"]
    assert result["model"] == "vertex_ai/gemini-3.5-flash"
    assert data["value_num"] == 8.1 and data["flag"] == "H"
    assert data["reference_range"]["source"] == "report"
    assert data["citation"] == {"page": 1, "bbox": [0.1, 0.2, 0.4, 0.25], "quote": "HbA1c 8.1 % 4.0 - 5.6 H"}
    assert data["ocr"] == {"engines": ["gemini"], "agreement": "single", "alternatives": []}
    assert data["extraction_model"] == "vertex_ai/gemini-3.5-flash"


def test_schema_invalid_reply_gets_one_repair_round(vertex):
    from app.llm import service

    route = vertex.post(f"{VERTEX}/gemini-3.5-flash:generateContent").mock(
        side_effect=[gemini_reply({"items": "not a list"}), gemini_reply({"items": [ITEM]})]
    )
    result = service.extract_document(b"img", "image/jpeg", "lab_report")
    assert route.call_count == 2
    assert len(result["items"]) == 1


def test_schema_invalid_twice_fails_closed(vertex):
    from app.llm import service
    from app.llm.provider import LLMProviderError

    vertex.post(f"{VERTEX}/gemini-3.5-flash:generateContent").mock(return_value=gemini_reply({"wrong": True}))
    with pytest.raises(LLMProviderError):
        service.extract_document(b"img", "image/jpeg", "lab_report")


def test_invalid_items_are_dropped_not_repaired(vertex):
    from app.llm import service

    bad = [{"kind": "diagnosis", "label": "x", "confidence": 0.9}, {"kind": "observation", "label": "", "confidence": 1}]
    vertex.post(f"{VERTEX}/gemini-3.5-flash:generateContent").mock(
        return_value=gemini_reply({"items": [ITEM, *bad, {**ITEM, "confidence": 7}]})
    )
    result = service.extract_document(b"img", "image/jpeg", "lab_report")
    assert [i["label"] for i in result["items"]] == ["HbA1c"]


def test_text_layer_pdf_is_read_without_ocr(vertex):
    import pymupdf

    from app.llm import service

    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 100), "Lab report  HbA1c 8.1 %  Ref 4.0 - 5.6", fontsize=11)
    pdf_bytes = doc.tobytes()
    route = vertex.post(f"{VERTEX}/gemini-3.5-flash:generateContent").mock(
        return_value=gemini_reply({"items": [{**ITEM, "bbox": [0.9, 0.9, 0.95, 0.95], "quote": "HbA1c 8.1 %"}]})
    )
    result = service.extract_document(pdf_bytes, "application/pdf", "lab_report")
    parts = json.loads(route.calls.last.request.content)["contents"][0]["parts"]
    assert not any("inline_data" in p or "inlineData" in p for p in parts)  # no page image sent
    assert "HbA1c 8.1 %" in result["extracted_text"]  # from the text layer
    cit = result["items"][0]["data"]["raw"]["citation"]
    x0, y0, x1, y1 = cit["bbox"]
    assert x0 < 0.5 and y0 < 0.2  # located on the page, not the model's guess
    assert result["items"][0]["data"]["ocr"]["engines"] == ["pdf_text_layer"]


def test_provider_error_marks_the_document_failed(vertex, db, session_factory, monkeypatch):
    from sqlalchemy import select

    from app.db.models import ClinicalItem, Document, DocumentStatus, DocumentType, Patient
    from app.workers import tasks

    vertex.post(f"{VERTEX}/gemini-3.5-flash:generateContent").mock(return_value=httpx.Response(500, json={}))
    monkeypatch.setattr("app.ingestion.pipeline.get_object", lambda key: b"img")
    patient = Patient(full_name="Test Patient", preferred_language="en")
    db.add(patient)
    db.flush()
    doc = Document(
        patient_id=patient.id,
        doc_type=DocumentType.lab_report,
        status=DocumentStatus.uploaded,
        filename="lab.jpg",
        content_type="image/jpeg",
        storage_key="k",
    )
    db.add(doc)
    db.commit()
    tasks.set_session_factory(session_factory)
    try:
        assert tasks.run_ingest(doc.id, attempt=0, final=True) == "failed"
    finally:
        tasks.set_session_factory(None)
    db.expire_all()
    stored = db.get(Document, doc.id)
    assert stored.status == DocumentStatus.failed
    assert "processing failed" in stored.error_reason
    assert db.execute(select(ClinicalItem).where(ClinicalItem.source_document_id == doc.id)).first() is None


# ---------------------------------------------------------------------------
# Second OCR engine (Sarvam Vision)
# ---------------------------------------------------------------------------
def _mock_sarvam_parse(router, text: str, bbox=(0.1, 0.2, 0.5, 0.25)):
    router.post(f"{SARVAM}/doc-ai/v1/job/parse").mock(
        return_value=httpx.Response(201, json={"job_id": "job-1", "status": "pending", "run_id": "run-1"})
    )
    router.get(f"{SARVAM}/doc-ai/v1/job/job-1/status").mock(
        return_value=httpx.Response(
            200,
            json={"job_id": "job-1", "status": "completed", "usage": {}, "created_at": "x", "updated_at": "x"},
        )
    )
    router.get(f"{SARVAM}/doc-ai/v1/job/job-1/results").mock(
        return_value=httpx.Response(
            200,
            json={
                "type": "digitise",
                "job_id": "job-1",
                "status": "completed",
                "usage": {},
                "documents": [
                    {
                        "filename": "lab.jpg",
                        "page_count": 1,
                        "pages": [
                            {
                                "page_num": 1,
                                "image_width": 1000,
                                "image_height": 1400,
                                "blocks": [
                                    {"block_id": "b1", "text": text, "layout_tag": "paragraph",
                                     "reading_order": 1, "bbox_norm": list(bbox)}
                                ],
                            }
                        ],
                    }
                ],
            },
        )
    )


def test_engines_that_agree_are_marked_agree(vertex, sarvam_key, monkeypatch):
    from app.llm import service

    monkeypatch.setattr(settings, "sarvam_vision_enabled", True)
    vertex.post(f"{VERTEX}/gemini-3.5-flash:generateContent").mock(
        return_value=gemini_reply({"items": [{**ITEM, "bbox": None, "quote": "HbA1c 8.1 %"}]})
    )
    _mock_sarvam_parse(vertex, "HbA1c 8.1 % 4.0 - 5.6 H")
    item = service.extract_document(b"img", "image/jpeg", "lab_report")["items"][0]
    assert item["data"]["ocr"]["agreement"] == "agree"
    assert item["data"]["ocr"]["engines"] == ["gemini", "sarvam"]
    assert item["data"]["raw"]["citation"]["bbox"] == [0.1, 0.2, 0.5, 0.25]  # box from Sarvam's block
    assert "ocr_disagreement" not in item["data"].get("review_reasons", [])


def test_engines_that_disagree_force_review_with_alternatives(vertex, sarvam_key, monkeypatch):
    from app.llm import service

    monkeypatch.setattr(settings, "sarvam_vision_enabled", True)
    vertex.post(f"{VERTEX}/gemini-3.5-flash:generateContent").mock(return_value=gemini_reply({"items": [ITEM]}))
    _mock_sarvam_parse(vertex, "HbA1c 6.1 % 4.0 - 5.6")
    item = service.extract_document(b"img", "image/jpeg", "lab_report")["items"][0]
    ocr = item["data"]["ocr"]
    assert ocr["agreement"] == "disagree"
    assert "6.1" in ocr["alternatives"]
    assert ocr["fields"]["value"] is False and ocr["fields"]["label"] is True
    assert "ocr_disagreement" in item["data"]["review_reasons"]
    assert item["confidence"] <= 0.5
    request = vertex.calls[1].request  # the Sarvam parse upload
    assert request.headers["api-subscription-key"] == "test-sarvam-key"


def test_second_engine_failure_is_single_unless_required(vertex, sarvam_key, monkeypatch):
    from app.llm import service
    from app.llm.provider import LLMProviderError

    monkeypatch.setattr(settings, "sarvam_vision_enabled", True)
    vertex.post(f"{VERTEX}/gemini-3.5-flash:generateContent").mock(return_value=gemini_reply({"items": [ITEM]}))
    vertex.post(f"{SARVAM}/doc-ai/v1/job/parse").mock(return_value=httpx.Response(503, json={}))
    item = service.extract_document(b"img", "image/jpeg", "lab_report")["items"][0]
    assert item["data"]["ocr"]["agreement"] == "single"
    assert item["data"]["ocr"]["secondary_status"] == "error"

    monkeypatch.setattr(settings, "sarvam_vision_required", True)
    with pytest.raises(LLMProviderError):
        service.extract_document(b"img", "image/jpeg", "lab_report")


# ---------------------------------------------------------------------------
# Embeddings and re-embedding
# ---------------------------------------------------------------------------
def test_gemini_embedding_asks_for_the_configured_width(vertex):
    from app.llm import service

    route = vertex.post(f"{VERTEX}/gemini-embedding-001:predict").mock(
        return_value=httpx.Response(
            200,
            json={"predictions": [{"embeddings": {"values": [0.01] * settings.embedding_dim,
                                                  "statistics": {"token_count": 3, "truncated": False}}}]},
        )
    )
    vectors = service.embed(["fever", "cough"])
    assert len(vectors) == 2 and all(len(v) == settings.embedding_dim for v in vectors)
    assert route.call_count == 2  # one input per request
    body = json.loads(route.calls.last.request.content)
    assert body["parameters"]["outputDimensionality"] == settings.embedding_dim


def test_wrong_embedding_width_fails_loudly(vertex):
    from app.llm import service
    from app.llm.provider import LLMProviderError

    vertex.post(f"{VERTEX}/gemini-embedding-001:predict").mock(
        return_value=httpx.Response(
            200,
            json={"predictions": [{"embeddings": {"values": [0.1] * 3, "statistics": {"token_count": 1, "truncated": False}}}]},
        )
    )
    with pytest.raises(LLMProviderError, match="EMBEDDING_DIM"):
        service.embed(["x"])


def test_reembed_job_fills_missing_embeddings(db, session_factory):
    from app.db.models import Chunk, Document, DocumentStatus, DocumentType, Patient
    from app.workers import tasks

    patient = Patient(full_name="Re Embed", preferred_language="en")
    db.add(patient)
    db.flush()
    doc = Document(patient_id=patient.id, doc_type=DocumentType.typed_note, status=DocumentStatus.extracted)
    db.add(doc)
    db.flush()
    for n in range(5):
        db.add(Chunk(patient_id=patient.id, document_id=doc.id, text=f"note {n}", embedding=None))
    db.commit()
    tasks.set_session_factory(session_factory)
    try:
        assert tasks.run_reembed(batch_size=2) == 5
        assert tasks.run_reembed() == 0  # nothing left to do
    finally:
        tasks.set_session_factory(None)
    db.expire_all()
    chunks = db.query(Chunk).filter(Chunk.document_id == doc.id).all()
    assert all(c.embedding is not None and len(c.embedding) == settings.embedding_dim for c in chunks)


# ---------------------------------------------------------------------------
# Faithfulness and completeness
# ---------------------------------------------------------------------------
DOC = str(uuid.uuid4())
FACTS = [
    {"kind": "observation", "label": "HbA1c", "value": "8.1", "unit": "%", "document_id": DOC,
     "citation_label": "Lab", "item_id": "i1", "verified": True},
    {"kind": "allergy", "label": "Penicillin", "value": None, "unit": None, "document_id": DOC,
     "citation_label": "Rx", "item_id": "i2", "verified": True},
    {"kind": "medication", "label": "Tab Glimepiride 1 mg", "value": "1-0-0", "unit": None, "document_id": DOC,
     "citation_label": "Rx", "item_id": "i3", "verified": True, "high_alert": True, "formulary_name": "Glimepiride"},
    {"kind": "medication", "label": "Tab Metformin 500 mg", "value": "1-0-1", "unit": None, "document_id": DOC,
     "citation_label": "Rx", "item_id": "i4", "verified": True, "high_alert": False},
]


def _sections(*lines: str) -> list[dict]:
    cite = [{"document_id": DOC, "label": "Lab"}]
    return [
        {"key": "labs", "title": "Labs", "items": [{"text": t, "citations": cite} for t in lines]},
        {"key": "flags", "title": "Flags", "items": []},
    ]


def test_llm_judge_drops_unsupported_lines(monkeypatch, vertex):
    from app.llm import service
    from app.safety.faithfulness import check_faithfulness

    monkeypatch.setattr(
        service,
        "judge_lines",
        lambda pairs, summary_ref=None: {0: {"verdict": "entailed"}, 1: {"verdict": "not_entailed"}},
    )
    sections, grounding = check_faithfulness(_sections("HbA1c 8.1 %", "HbA1c improving on insulin"), FACTS)
    assert [i["text"] for i in sections[0]["items"]] == ["HbA1c 8.1 %"]
    assert grounding["score"] == 0.5 and grounding["dropped_count"] == 1
    assert grounding["method"].startswith("llm-judge")


def test_numeric_check_overrides_an_entailed_verdict(monkeypatch, vertex):
    from app.llm import service
    from app.safety.faithfulness import check_faithfulness

    monkeypatch.setattr(service, "judge_lines", lambda pairs, summary_ref=None: {0: {"verdict": "entailed"}})
    monkeypatch.setattr(settings, "faithfulness_action", "flag")
    sections, grounding = check_faithfulness(_sections("HbA1c 9.4 %"), FACTS)
    item = sections[0]["items"][0]
    assert item["grounded"] is False and grounding["unsupported_count"] == 1


def test_judge_failure_falls_back_to_the_lexical_check(monkeypatch, vertex):
    from app.safety.faithfulness import check_faithfulness

    vertex.post(f"{VERTEX}/gemini-3.5-flash-lite:generateContent").mock(return_value=httpx.Response(500, json={}))
    sections, grounding = check_faithfulness(_sections("HbA1c 8.1 %"), FACTS)
    assert "judge unavailable" in grounding["method"]
    assert sections[0]["items"][0]["grounded"] is True


def test_judge_request_goes_to_the_judge_model(vertex):
    from app.safety.faithfulness import check_faithfulness

    route = vertex.post(f"{VERTEX}/gemini-3.5-flash-lite:generateContent").mock(
        return_value=gemini_reply({"verdicts": [{"id": 0, "verdict": "entailed"}]})
    )
    _, grounding = check_faithfulness(_sections("HbA1c 8.1 %"), FACTS)
    assert route.called and grounding["score"] == 1.0
    claims = json.loads(json.loads(route.calls.last.request.content)["contents"][0]["parts"][0]["text"])["claims"]
    assert claims[0]["claim"] == "HbA1c 8.1 %" and "HbA1c 8.1 %" in claims[0]["source"]


def test_completeness_gate_requires_allergies_and_high_alert_medicines():
    from app.safety.faithfulness import completeness_gate, incomplete_flag

    sections = [
        {"key": "medications", "items": [{"text": "Metformin 500 mg 1-0-1"}]},
        {"key": "flags", "items": [{"text": "Penicillin allergy mentioned only in flags"}]},
    ]
    gate = completeness_gate(sections, FACTS)
    assert gate["complete"] is False
    assert {m["label"] for m in gate["missing"]} == {"Penicillin", "Tab Glimepiride 1 mg"}
    flag = incomplete_flag(gate, FACTS)
    assert flag["severity"] == "high" and "Summary incomplete" in flag["text"]
    assert flag["citations"][0]["document_id"] == DOC

    sections[0]["items"].append({"text": "Glimepiride 1 mg once daily; allergy to penicillin"})
    assert completeness_gate(sections, FACTS)["complete"] is True


# ---------------------------------------------------------------------------
# Speech-to-text and translation (Sarvam)
# ---------------------------------------------------------------------------
def test_voice_uses_sarvam_when_configured(sarvam_key):
    from app.voice import transcribe

    with respx.mock() as router:
        route = router.post(f"{SARVAM}/speech-to-text").mock(
            return_value=httpx.Response(
                200, json={"request_id": "r1", "transcript": "बुखार तीन दिन से", "language_code": "hi-IN",
                           "language_probability": 0.97}
            )
        )
        out = transcribe(b"RIFF....WAVE", filename="intake.wav", lang="hi")
    assert out["text"] == "बुखार तीन दिन से" and out["lang"] == "hi" and out["stub"] is False
    request = route.calls.last.request
    assert request.headers["api-subscription-key"] == "test-sarvam-key"
    assert b'name="model"' in request.content and b"saaras:v4" in request.content
    assert b"hi-IN" in request.content


def test_voice_provider_failure_never_returns_canned_text(sarvam_key):
    from app.voice import StubNotAllowedError, transcribe

    with respx.mock() as router:
        router.post(f"{SARVAM}/speech-to-text").mock(return_value=httpx.Response(400, json={"error": "too long"}))
        with pytest.raises(StubNotAllowedError):
            transcribe(b"audio", filename="a.wav", lang="hi")


def test_translation_uses_sarvam_and_keeps_the_dose_gate(sarvam_key):
    from app.language.translate import translate_text

    with respx.mock() as router:
        route = router.post(f"{SARVAM}/translate").mock(
            return_value=httpx.Response(200, json={"request_id": "r", "translated_text": "मेटफॉर्मिन 500mg दिन में दो बार",
                                                   "source_language_code": "en-IN"})
        )
        assert translate_text("Metformin 500mg twice daily", "hi") == "मेटफॉर्मिन 500mg दिन में दो बार"
        body = json.loads(route.calls.last.request.content)
        assert body["model"] == "sarvam-translate:v1" and body["target_language_code"] == "hi-IN"
        assert body["numerals_format"] == "international"

        route.mock(return_value=httpx.Response(200, json={"translated_text": "मेटफॉर्मिन 50mg", "source_language_code": "en-IN"}))
        # A translation that changed the dose is rejected; the source stays.
        assert translate_text("Metformin 500mg twice daily", "hi") == "Metformin 500mg twice daily"


# ---------------------------------------------------------------------------
# Langfuse redaction
# ---------------------------------------------------------------------------
def _capture_callback(monkeypatch, capture_content: bool) -> list:
    import litellm
    from litellm.integrations.custom_logger import CustomLogger

    from app.llm import observability

    for var in ("LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY", "LANGFUSE_HOST"):
        monkeypatch.setenv(var, "placeholder")  # restored after the test
    monkeypatch.setattr(observability, "_configured", None)
    monkeypatch.setattr(litellm, "turn_off_message_logging", litellm.turn_off_message_logging)
    monkeypatch.setattr(settings, "langfuse_public_key", "pk-test")
    monkeypatch.setattr(settings, "langfuse_secret_key", "sk-test")
    monkeypatch.setattr(settings, "langfuse_host", "http://langfuse:3000")
    monkeypatch.setattr(settings, "langfuse_capture_content", capture_content)
    monkeypatch.setattr(litellm, "success_callback", [])
    monkeypatch.setattr(litellm, "failure_callback", [])
    monkeypatch.setattr(litellm, "callbacks", [])
    assert observability.configure(force=True) is True
    assert "langfuse" in litellm.success_callback and "langfuse" in litellm.failure_callback
    assert litellm.turn_off_message_logging is (not capture_content)
    # Swap the real Langfuse sender for a recorder: redaction is applied by
    # LiteLLM before any callback, so the recorder sees what Langfuse would.
    litellm.success_callback.remove("langfuse")
    litellm.failure_callback.remove("langfuse")
    seen: list = []

    class Recorder(CustomLogger):
        def log_success_event(self, kwargs, response_obj, start_time, end_time):
            seen.append(
                (
                    kwargs["standard_logging_object"],
                    response_obj.choices[0].message.content,
                    (kwargs.get("litellm_params") or {}).get("metadata") or {},
                )
            )

    litellm.callbacks = [Recorder()]
    reply = litellm.completion(
        model="gpt-4o-mini",
        messages=[{"role": "user", "content": "Patient Ravi Kumar, HbA1c 9.1"}],
        mock_response="summary for Ravi Kumar",
        metadata=observability.metadata("summary", patient_id="p-1"),
    )
    assert reply.choices[0].message.content == "summary for Ravi Kumar"  # caller unaffected
    for _ in range(100):
        if seen:
            break
        time.sleep(0.05)
    return seen


def test_langfuse_gets_metadata_only_by_default(monkeypatch):
    seen = _capture_callback(monkeypatch, capture_content=False)
    log, content, meta = seen[0]
    dumped = json.dumps(log, default=str)
    assert "Ravi" not in dumped and "Ravi" not in content
    # What the Langfuse integration names the trace with: ids only.
    assert meta["trace_name"] == "docmate.summary"
    assert meta["trace_metadata"] == {"patient_id": "p-1"}
    assert "Ravi" not in json.dumps(meta, default=str)


def test_langfuse_content_capture_is_opt_in(monkeypatch):
    seen = _capture_callback(monkeypatch, capture_content=True)
    assert "Ravi" in json.dumps(seen[0][0], default=str)
