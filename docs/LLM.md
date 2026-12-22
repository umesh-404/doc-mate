# AI layer

`backend/app/llm/` is the only place in the backend that calls a model
provider. Feature code (ingestion, RAG, voice, language) imports
`app.llm.service` and never touches a provider SDK. Model calls go through
LiteLLM (pinned `>=1.114,<2`); Sarvam AI is called directly over HTTPS
(`app/llm/sarvam.py`) because LiteLLM has no route for its document,
speech or translate APIs.

The design rule: **patient data is processed in India, or the app does not
start.** Every setting below exists to make that true or to make the output
safer to show a doctor. Doc-mate never diagnoses.

- [Layout](#layout)
- [Modes](#modes)
- [Data residency: what is guaranteed and what is not](#data-residency)
- [Vertex AI setup](#vertex-ai-setup)
- [Extraction pipeline](#extraction-pipeline)
- [Formulary](#formulary)
- [Embeddings](#embeddings)
- [Summary safety](#summary-safety)
- [Sarvam: speech, translation, second OCR engine](#sarvam)
- [Langfuse tracing](#langfuse)
- [Gold-set evaluation](#gold-set-evaluation)
- [Environment variables](#environment-variables)
- [Costs](#costs)
- [Self-hosted models](#self-hosted-models)
- [Open items](#open-items)
- [Sources](#sources)

## Layout

| File | Role |
|------|------|
| `service.py` | Public API. Chooses stub or real mode and delegates. |
| `stub.py` | Deterministic offline output (default; never real clinical data). |
| `provider.py` | LiteLLM calls: JSON-schema completions with pydantic validation, summary, judge, embeddings. |
| `extraction.py` | Real-mode extraction: PDF text layer, page rendering, Gemini, optional Sarvam cross-check. |
| `pdf.py` | PyMuPDF: text-layer detection, page rendering (150 dpi), quote to bounding box. |
| `ocr_compare.py` | Field-by-field agreement between Gemini and Sarvam Vision. |
| `sarvam.py` | Sarvam Doc AI, speech-to-text and translate client (bounded retries). |
| `residency.py` | The India data-residency guard. |
| `models.py` | Default Vertex model ids. |
| `observability.py` | Langfuse through LiteLLM callbacks, with redaction. |

Outside `app/llm/`: `app/ingestion/postprocess.py` (deterministic shaping of
items), `app/formulary/` (NLEM 2022 matching), `app/safety/faithfulness.py`
(summary checks), `app/eval/gold.py` (gold-set gate).

Public contract (`app.llm.service`):

```python
extract_document(file_bytes, mime, doc_type, seed=None, document_id=None, filename=None)
  -> {"extracted_text": str, "items": [...], "model": str}
generate_summary(patient, items) -> [ {key, title, items:[{text, citations, ...}]}, ... ]
embed(texts) -> list[list[float]]          # each EMBEDDING_DIM long, or it raises
judge_lines(pairs, summary_ref=None)       # real mode only
speech_to_text(audio, filename, lang)      # None when Sarvam is not configured
translate(text, lang)                      # Sarvam, then the LLM, else None
is_stub_mode() -> bool
```

## Modes

- **Stub mode** (default): `LLM_PROVIDER` empty or `stub`, or the provider
  is not fully configured. Output is deterministic, marked `data.stub = true`,
  and only for demos and tests. `ALLOW_STUB=false` (forced in production)
  makes routes fail instead of serving stub text.
- **Real mode**: `LLM_PROVIDER=vertex_ai` with `VERTEX_PROJECT` and
  credentials, or a self-hosted provider with `LLM_API_BASE`.

Any provider failure in real mode **fails closed**: the document is marked
`failed` with a generic reason and no items are written; no stub output is
substituted. Retries are bounded (`LLM_MAX_RETRIES`, default 2) with a
timeout per call (`LLM_TIMEOUT_SECONDS`, default 60), plus the job queue's
own retry policy.

## Data residency

`DATA_RESIDENCY=india` (the default; `none` is refused in production) makes
`assert_safe_for_environment()` refuse to start, in **every** environment,
when any configured endpoint is outside India. It checks:

| What | Allowed | Refused |
|------|---------|---------|
| `LLM_PROVIDER` | `vertex_ai`; self-hosted `ollama`, `vllm`, `hosted_vllm`, `openai_compatible` | `gemini` (Google AI Studio), `openai`, any other hosted provider |
| `VERTEX_LOCATION` | `asia-south1` (Mumbai) | `global`, every other region, `asia-south2` (not listed for Gemini) |
| Model ids | `vertex_ai/...` | `gemini/...`, `openai/gpt...` and other hosted routes |
| LiteLLM region routing | the location you set | a model whose LiteLLM entry would silently send it to another region |
| `LLM_API_BASE` | private IPs, `localhost`, in-network service names, `RESIDENCY_EXTRA_HOSTS` | any other public host, AI Studio, `aiplatform.googleapis.com` (global) |
| `SARVAM_BASE_URL` | `api.sarvam.ai` | others unless listed in `RESIDENCY_EXTRA_HOSTS` |
| `LANGFUSE_HOST` | self-hosted (private or listed host) | empty (the SDK would default to Langfuse Cloud), `cloud.langfuse.com`, `us.cloud.langfuse.com` |

Sarvam requests are also checked at call time (`assert_url_allowed`).

In production the network enforces the same list. The api and worker have no
direct internet route; their HTTPS goes through `egress-proxy`, which tunnels
only to the hosts in `deploy/egress-proxy/allowlist.txt` (see
[DEPLOYMENT.md](DEPLOYMENT.md)). A new endpoint needs both: the residency guard
must accept it and the allow-list must name it.

**What this guarantees:** no request leaves for an endpoint that is not in
India or on your own network, as far as configuration can determine.

**What it does not guarantee, and what you must do:**

1. **Vertex ML processing in Mumbai needs Provisioned Throughput.** Google's
   data-residency page lists gemini-3.5-flash and gemini-3.5-flash-lite for
   ML processing in asia-south1, but for this region only Single Zone
   Provisioned Throughput (or batch) keeps processing in the region.
   Standard pay-as-you-go online calls are not covered. Production
   therefore requires `VERTEX_ML_PROCESSING=provisioned_throughput`, which is
   your written statement that PT is bought for the project; set
   `VERTEX_REQUEST_TYPE=dedicated` so calls never spill over to PayGo.
   Gemini 3.6 and later are not offered in India; do not change the models
   without re-checking the table.
2. **Data at rest** in Vertex (logging, caching) is governed by Google's terms
   for the project. Turn off Vertex request-response logging, and accept
   that the abuse-monitoring exemption is a separate request to Google.
3. **Sarvam** states that data is processed and stored in India. Doc AI keeps
   uploads for 45 days by default; ask Sarvam for zero retention in writing
   before production. Their DPDP status is listed as in progress.
4. Contracts: a DPA with Google Cloud and with Sarvam is still needed under
   the DPDP Act. The guard is configuration, not a legal basis.

## Vertex AI setup

1. Create a GCP project for production. Enable the Vertex AI API.
2. Buy **Single Zone Provisioned Throughput in asia-south1** for the
   models you use (Console → Vertex AI → Provisioned Throughput). Without it,
   only `VERTEX_ML_PROCESSING=unconfirmed` is honest, and production refuses to
   start.
3. Create a service account, for example `docmate-llm@<project>.iam.
   gserviceaccount.com`, and give it **only** `roles/aiplatform.user` (Vertex
   AI User) on the project.
4. Either mount its JSON key read-only and set `VERTEX_CREDENTIALS_FILE`
   (or `GOOGLE_APPLICATION_CREDENTIALS`), or use workload identity/ADC and
   set `VERTEX_USE_ADC=true`. Never put the key in an env var or the repo.
5. Turn off request-response logging for the project, and file the
   abuse-monitoring exemption request if your DPA requires it.
6. Set:

   ```bash
   LLM_PROVIDER=vertex_ai
   VERTEX_PROJECT=<project-id>
   VERTEX_LOCATION=asia-south1
   VERTEX_CREDENTIALS_FILE=/run/secrets/vertex-sa.json
   VERTEX_REQUEST_TYPE=dedicated
   VERTEX_ML_PROCESSING=provisioned_throughput
   ```

7. Check it: `python scripts/test_llm.py`, then run the gold set
   (`python -m app.eval.gold run`).

Default models (`app/llm/models.py`; override with `LLM_MODEL_MULTIMODAL`,
`LLM_MODEL_REASONING`, `LLM_MODEL_JUDGE`, `EMBEDDING_MODEL`):

| Use | Model |
|-----|-------|
| Extraction (images, scanned pages, text) | `vertex_ai/gemini-3.5-flash` |
| Summary and translation fallback | `vertex_ai/gemini-3.5-flash` |
| Faithfulness judge | `vertex_ai/gemini-3.5-flash-lite` |
| Embeddings | `vertex_ai/gemini-embedding-001` at 768 dimensions |

`gemini-2.5-flash` was retired on 2026-10-20 and is not a default. Temperature
is not sent (it is deprecated for Gemini 3 and later).

## Extraction pipeline

`extraction.extract()` in real mode:

1. **PDFs**: PyMuPDF reads each page. A page with at least 20 characters of
   text layer is sent as text only; other pages are rendered at 150 dpi and
   sent as images. For text-layer pages the cited quote is located on the
   page, so the bounding box comes from the PDF, not the model; a model box
   for a text page is dropped. Images go to the model as is; plain text is
   sent as text.
2. **Gemini** answers through `response_format` with a JSON schema (sent as
   `responseJsonSchema`). The reply is validated with pydantic; one repair
   round is allowed, after which the call fails. Replies cut off by length or
   blocked by a content filter fail. Items that do not match the item schema
   (unknown kind, empty label, out-of-range confidence) are dropped, never
   repaired.
3. **Sarvam Vision** (optional, `SARVAM_VISION_ENABLED=true`): images and
   scanned pages are also parsed by Sarvam Doc AI. Label, value, unit and
   dose are compared with Gemini's. On disagreement the item gets
   `review_reasons += ["ocr_disagreement"]`, confidence capped at 0.5, and the
   other reading in `data.ocr.alternatives`. A Sarvam failure marks
   `secondary_status: "error"` unless `SARVAM_VISION_REQUIRED=true`, in which
   case the document fails.
4. **Post-processing** (`app/ingestion/postprocess.py`, deterministic) writes
   the `ClinicalItem.data` contract:

   | Key | Meaning |
   |-----|---------|
   | `value_num` | Number parsed from the value. Never from dates, times, dosing patterns (`1-0-1`), ranges or ratios (`120/80`). A date in the value slot is moved to `date` and flagged `date_in_value`. |
   | `reference_range` | `{low, high, text, source}`: `report` when printed, else `typical` from built-in adult ranges (unit must match). |
   | `flag` | `H`, `L`, `N`, `A` or null: printed flag first, else derived from the range. |
   | `citation` | `{page, bbox, quote}`; bbox normalised `[x0, y0, x1, y1]` or null, quote at most 200 characters. |
   | `ocr` | `{engines, agreement: agree/disagree/single, alternatives}`. |
   | `formulary` | NLEM match for medicines (below). |
   | `extraction_model`, `extraction_version` | What produced the item. |

   Units are normalised for spelling only (`mg/dl` → `mg/dL`, `/cumm` →
   `/µL`). No unit conversion is done.

Nothing extracted is shown in a summary until a human verifies it.

## Formulary

`app/formulary/` matches medicine labels to the **National List of Essential
Medicines 2022** (385 medicines), with high-alert flags.

- Labels are cleaned (dosage forms, strengths, dosing patterns), then matched
  exactly, through synonyms (USAN to INN, e.g. epinephrine → adrenaline), then
  with rapidfuzz `token_sort_ratio` ≥ 85. Two candidates within 5 points mark
  the match `ambiguous`. Combinations are split on `+`.
- A medicine not found is kept as written, with `formulary.matched = false`
  and `review_reasons += ["drug_not_in_formulary"]`. It is never replaced with
  a guess.
- High-alert flags follow ISMP's acute-care categories as published in their
  2024 list: insulins, anticoagulants, opioids, antineoplastics, IV
  adrenergic agonists and antagonists, oral sulfonylureas, methotrexate,
  concentrated potassium chloride and others. Categories that need route or
  concentration (e.g. IV only) are flagged for every route: this over-flags
  on purpose.
- Brand names are not shipped (no licence-clear public list was found).
  Hospitals can add their own map with `FORMULARY_ALIASES_PATH` (JSON
  `{"aliases": {"Brand": "Generic"}}`; unknown generics are ignored).
- Provenance is in the `_provenance` header of
  `app/formulary/data/nlem2022.json`, rebuilt by `scripts/build_formulary.py`.

## Embeddings

- `EMBEDDING_DIM` (default 768) sets the pgvector column. Migration
  `0007_ai_layer` alters `chunks.embedding` to `vector(EMBEDDING_DIM)` and adds an
  HNSW index (`vector_cosine_ops`, pgvector ≥ 0.5.0; HNSW supports up to
  2,000 dimensions for `vector`).
- Changing the width clears existing embeddings (they cannot be cast; they
  are derived data). Refill them with `python -m app.cli reembed` (queues
  `docmate.reembed_chunks` on the `embed` queue; `--inline` runs it now,
  `--all` re-embeds every chunk after a model change at the same width).
  Retrieval skips null embeddings meanwhile; structured facts are not
  affected.
- `gemini-embedding-001` is called one text per request with
  `outputDimensionality = EMBEDDING_DIM`; a vector of the wrong width raises.
- The stub keeps producing deterministic vectors of `EMBEDDING_DIM`.

## Summary safety

1. Only verified items reach the summary prompt. The patient's name is not
   sent. Every line must cite its sources.
2. **Faithfulness** (`app/safety/faithfulness.py`): every non-flag line is
   checked against the text of the facts it cites. The numeric check always
   runs (numbers in the line must appear in the source). In real mode
   (`FAITHFULNESS_MODE=auto`) an LLM judge (`LLM_MODEL_JUDGE`) labels each line
   `entailed`, `not_entailed` or `unclear`; a line passes only if the judge
   says entailed **and** the numeric check passes. Failing lines are dropped
   (`FAITHFULNESS_ACTION=drop`) or kept with `grounded: false` (`flag`). If the
   judge call fails, the lexical check decides and the method says so. The
   score, method and counts are stored in `generation_metadata.grounding`
   and returned as `grounding`.
3. **Citation locations** (`app/rag/citations.py`): each summary citation
   carries optional `page` (1-based), `bbox` (normalised `[x0, y0, x1, y1]`)
   and `quote` (at most 200 characters), so the source viewer opens the cited
   page and highlights the value. They come from the cited item's
   `data["citation"]` when the line names that item's label. A location the
   model returns is used only when no item supplies one, and only if it
   validates: a positive page, a box inside 0..1, and a quote that appears in
   the cited document's own text. The summary schema the provider sends today
   asks only for `document_id` and `label`, so in practice the locations come
   from the items. The faithfulness check runs unchanged on the located lines.
4. **Completeness gate**: every verified allergy and every verified
   high-alert medicine must appear in a non-flag line. If any is missing the
   summary is marked `completeness.complete = false` and a high-severity flag
   naming the missing items is put first in the flags section.

An NLI model (e.g. a DeBERTa cross-encoder) was considered for step 2 and
not used: it would add torch to the image and its licence could not be
confirmed.

## Sarvam

Sarvam AI (`api.sarvam.ai`, header `api-subscription-key`) is used for:

| Feature | Endpoint | Model | Notes |
|---------|----------|-------|-------|
| Voice intake | `POST /speech-to-text` | `saaras:v4` (`SARVAM_STT_MODEL`) | Clips under 30 s on the REST API. Language from the form (`hi` → `hi-IN`), else auto. A failure returns 503 "transcription unavailable"; no canned text. |
| Translation | `POST /translate` | `sarvam-translate:v1` (`SARVAM_TRANSLATE_MODEL`) | Formal mode, international numerals, 2,000 characters per call (1,000 for `mayura:v1`). |
| Second OCR engine | `POST /doc-ai/v1/job/parse`, then status and results | `sarvam-vision-v1` | Off by default. Polls every `SARVAM_VISION_POLL_SECONDS` up to `SARVAM_VISION_MAX_WAIT_SECONDS`. |

Set `SARVAM_API_KEY` in the secrets file; it is never logged, and errors
report only the HTTP status. Order of engines: speech uses Sarvam, then
on-device faster-whisper, then the stub (if allowed); translation uses
Sarvam, then the LLM, then the glossary. Every translation still passes the
number and dose gate: if any number, dose or unit differs from the source,
the source text is shown instead.

## Langfuse

Tracing is on when `LANGFUSE_PUBLIC_KEY` and `LANGFUSE_SECRET_KEY` are set. It
uses LiteLLM's `langfuse` success and failure callbacks (Langfuse SDK
`>=4.7,<5`).

- `LANGFUSE_HOST` must be a **self-hosted** Langfuse (for example
  `http://langfuse:3000` on the same Docker network). Langfuse Cloud is
  refused under `DATA_RESIDENCY=india`.
- `LANGFUSE_CAPTURE_CONTENT=false` (default) sets
  `litellm.turn_off_message_logging`, so prompts and completions reach every
  callback as `redacted-by-litellm`. Traces carry the model, latency, tokens,
  cost, purpose (`docmate.extract`, `docmate.summary`, ...) and record ids
  only. The app itself still gets the real reply.
- Set it to `true` only on a non-production stack with synthetic data.

## Gold-set evaluation

`python -m app.eval.gold run` scores real-mode extraction on a de-identified
gold set and is the release gate.

- The gold set holds patient-derived data and lives **outside git**:
  `GOLD_SET_PATH=/srv/docmate/gold-set` (a `manifest.json` plus files; the schema
  is in `app/eval/gold.py`). Aim for 300-500 documents from the pilot
  hospital, labelled by two people.
- Metrics: per-field precision and recall for label, value, unit and date,
  and the hallucination rate (predicted items matching nothing expected).
- Thresholds: `app/eval/gold_thresholds.toml` (or `GOLD_THRESHOLDS_PATH`). Exit
  0 = pass, 1 = a threshold missed, 2 = configuration error (no set, stub
  mode). The shipped thresholds are starting targets: set them from your
  first measured baseline, then only raise them.
- `tests/fixtures/gold_synthetic/` is a two-document synthetic set for tests,
  not an evaluation.

## Environment variables

| Variable | Default | Purpose |
|----------|---------|---------|
| `LLM_PROVIDER` | empty (stub) | `vertex_ai`, or self-hosted `ollama`/`vllm`/`hosted_vllm`/`openai_compatible` |
| `VERTEX_PROJECT` | | GCP project id |
| `VERTEX_LOCATION` | `asia-south1` | Must stay `asia-south1` |
| `VERTEX_CREDENTIALS_FILE` | | Service-account JSON path (or `GOOGLE_APPLICATION_CREDENTIALS`) |
| `VERTEX_USE_ADC` | `false` | Use Application Default Credentials instead of a file |
| `VERTEX_REQUEST_TYPE` | | `dedicated` to use Provisioned Throughput only |
| `VERTEX_ML_PROCESSING` | `unconfirmed` | `provisioned_throughput` required in production |
| `LLM_MODEL_MULTIMODAL`, `LLM_MODEL_REASONING`, `LLM_MODEL_JUDGE`, `EMBEDDING_MODEL` | see Vertex defaults | Model overrides |
| `EMBEDDING_DIM` | `768` | Vector width; 1 to 2,000 |
| `LLM_TIMEOUT_SECONDS` / `LLM_MAX_RETRIES` | `60` / `2` | Per call |
| `LLM_API_BASE` | | Self-hosted endpoint |
| `DATA_RESIDENCY` | `india` | `none` disables the guard (refused in production) |
| `RESIDENCY_EXTRA_HOSTS` | | In-India hosts you vouch for, comma separated |
| `SARVAM_API_KEY` | | Secret; enables Sarvam speech and translation |
| `SARVAM_BASE_URL` | `https://api.sarvam.ai` | |
| `SARVAM_VISION_ENABLED` / `SARVAM_VISION_REQUIRED` | `false` / `false` | Second OCR engine |
| `SARVAM_VISION_MODEL`, `SARVAM_VISION_LANGUAGE` | `sarvam-vision-v1`, `en-IN` | |
| `SARVAM_VISION_POLL_SECONDS`, `SARVAM_VISION_MAX_WAIT_SECONDS` | `2`, `120` | |
| `SARVAM_STT_MODEL`, `SARVAM_TRANSLATE_MODEL`, `SARVAM_TIMEOUT_SECONDS` | `saaras:v4`, `sarvam-translate:v1`, `30` | |
| `FAITHFULNESS_MODE` / `FAITHFULNESS_ACTION` | `auto` / `drop` | `lexical` to skip the judge; `flag` to keep failing lines marked |
| `LANGFUSE_HOST`, `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY` | | Self-hosted tracing |
| `LANGFUSE_CAPTURE_CONTENT` | `false` | Send prompts and completions to Langfuse |
| `FORMULARY_ALIASES_PATH` | | Hospital brand-to-generic map |
| `GOLD_SET_PATH`, `GOLD_THRESHOLDS_PATH` | | Gold-set evaluation |
| `LITELLM_LOCAL_MODEL_COST_MAP` | `True` (set by the app) | Use LiteLLM's bundled model map, not a live download |

## Costs

List prices in USD per 1 million tokens, **taken from LiteLLM's bundled
model price map (1.114.2), a secondary source**. Check them against Google's
Vertex AI pricing page before budgeting. Provisioned Throughput is billed
per GSU per term, not per token, and is the main cost of residency.

| Model | Input | Output |
|-------|-------|--------|
| gemini-3.5-flash | $1.50 | $9.00 |
| gemini-3.5-flash-lite | $0.30 | $2.50 |
| gemini-embedding-001 | $0.15 | n/a |
| text-embedding-005 (768 dimensions) | $0.10 | n/a |

Rough order of magnitude for one OPD patient (two to four documents, one
summary, one judge pass): a few thousand input tokens and about a thousand
output tokens with Flash, so on the order of US $0.01 to $0.03 at PayGo list
prices. Sarvam prices are per request or per page; see their pricing page.

## Self-hosted models

For hospitals that cannot use a cloud provider, serve an open model on your
own GPU behind an OpenAI-compatible API (Ollama or vLLM) and set:

```bash
LLM_PROVIDER=vllm                       # or ollama
LLM_API_BASE=http://vllm:8000/v1        # private address or RESIDENCY_EXTRA_HOSTS
LLM_MODEL_MULTIMODAL=hosted_vllm/<model>
LLM_MODEL_REASONING=hosted_vllm/<model>
EMBEDDING_MODEL=hosted_vllm/<embedding-model>
EMBEDDING_DIM=<that model's width>      # then: python -m app.cli reembed
VLLM_API_KEY=local                      # <PROVIDER>_API_KEY; any value leaves stub mode
```

The residency guard accepts private addresses, `localhost` and in-network
service names. Run the gold set before using a self-hosted model on
patients; open models have not been evaluated here.

## Open items

These could not be confirmed from primary sources while building (several
official pages were not reachable) and must be checked before production:

- [ ] **gemini-embedding-001 in asia-south1**: confirm availability and ML
  processing in region. If not covered, use `text-embedding-005` or a
  self-hosted embedding model, then re-embed.
- [ ] **Vertex data-residency table and the PT requirement** for
  asia-south1: re-read the current Google page before signing.
- [ ] **`responseJsonSchema`** with Gemini 3.5 on Vertex: confirm with one
  live call (`scripts/test_llm.py`); the request shape is LiteLLM's.
- [ ] **Sarvam API docs and retention contract**: the client follows the
  official `sarvamai` SDK (0.1.52) because docs.sarvam.ai was not reachable.
  Get zero retention for Doc AI in writing.
- [ ] **ISMP list**: the high-alert rules were built from published
  excerpts of the 2024 acute-care list; check them against the PDF.
- [ ] **NLEM 2022 data**: rebuilt from two independent public extractions
  (385 medicines, 348 cross-checked); regenerate from the official PDF
  (SHA-256 recorded in the provenance header).
- [ ] **Prices**: confirm on Google's and Sarvam's pricing pages.
- [ ] **Gold set**: collect, label, and set real thresholds.

## Sources

- Google Cloud, Generative AI on Vertex AI: data residency, locations,
  Provisioned Throughput and model lifecycle pages
  (`cloud.google.com/vertex-ai/generative-ai/docs/...`), read through search
  excerpts, plus implementation notes quoting them in GitHub issues
  msriv/voyagami#299 and Kuruin/MediSynth#5.
- LiteLLM 1.114.2 source: Vertex route, `response_format` mapping, embedding
  `outputDimensionality`, `extra_headers`, `turn_off_message_logging`, the
  Langfuse callback, and the bundled model price map. Request shapes were
  checked with respx against the installed package.
- Sarvam AI: official Python SDK `sarvamai` 0.1.52 (PyPI) for the Doc AI,
  speech-to-text and translate request and response types; Sarvam trust
  centre for residency, retention and DPDP status.
- Langfuse Python SDK 4.18 (PyPI) and LiteLLM's Langfuse integration.
- pgvector README (HNSW since 0.5.0, 2,000-dimension limit for `vector`).
- NLEM 2022 (Ministry of Health and Family Welfare): extractions in GitHub
  repositories drmanojkurmana/StewardMD (`data/india/nlem2022.json`) and
  shubhambiswastechshu/honeycomb (`nlem_2022.json`, NPPA gazette).
- ISMP List of High-Alert Medications in Acute Care Settings (2024), via
  published excerpts.
- PyMuPDF documentation (`pymupdf` module, `Page.search_for`,
  `Page.get_pixmap`).
