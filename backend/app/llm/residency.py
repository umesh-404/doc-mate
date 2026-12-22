"""Data-residency guard: patient data may only go to endpoints inside India.

With ``DATA_RESIDENCY=india`` (the default) :func:`residency_problems` lists
every configured provider or endpoint that is not on the in-India allow-list.
``app.core.config.assert_safe_for_environment`` refuses to start the API (and
the worker and CLI, which call it too) when that list is not empty.

The allow-list, and why each entry is on it (sources in docs/LLM.md):

* **Vertex AI, location asia-south1 (Mumbai)** with ``vertex_ai/`` models.
  Google's data-residency page lists asia-south1 for data at rest and for ML
  processing of the Gemini Flash models served there. For online calls the
  in-region ML-processing guarantee in asia-south1 needs Single Zone
  Provisioned Throughput; production additionally requires
  ``VERTEX_ML_PROCESSING=provisioned_throughput`` (app.core.config). No other
  Indian Vertex region is allowed: asia-south2 is not listed for the Gemini
  models this app uses. The ``global`` endpoint is refused (no residency
  promise), and so is Gemini through AI Studio
  (``generativelanguage.googleapis.com``, LiteLLM's ``gemini/`` route).
* **Sarvam** at ``api.sarvam.ai``: Sarvam states complete data residency in
  India. Retention is a separate contract question (docs/LLM.md).
* **Self-hosted servers** (Ollama, vLLM, Langfuse, a private Sarvam
  deployment): loopback / private addresses, or hosts the owner lists in
  ``RESIDENCY_EXTRA_HOSTS`` and thereby attests are in India.

Nothing here makes a network call.
"""

from __future__ import annotations

import ipaddress
from typing import TYPE_CHECKING
from urllib.parse import urlparse

if TYPE_CHECKING:  # pragma: no cover
    from app.core.config import Settings

#: Vertex AI locations whose Gemini ML processing stays in India.
INDIA_VERTEX_LOCATIONS = frozenset({"asia-south1"})

#: Public hosts known to process data in India.
INDIA_PUBLIC_HOSTS = frozenset({"api.sarvam.ai", "asia-south1-aiplatform.googleapis.com"})

#: Hosts that are never acceptable for patient data under the residency rule.
DENIED_HOSTS = frozenset(
    {
        "generativelanguage.googleapis.com",  # Gemini via AI Studio
        "aiplatform.googleapis.com",  # Vertex global endpoint
        "cloud.langfuse.com",
        "us.cloud.langfuse.com",
        "eu.cloud.langfuse.com",
        "jp.cloud.langfuse.com",
        "hipaa.cloud.langfuse.com",
    }
)

#: Self-hosted provider ids (an OpenAI-compatible or Ollama server).
SELF_HOSTED_PROVIDERS = frozenset({"ollama", "vllm", "hosted_vllm", "openai_compatible"})

#: LiteLLM model prefixes that route to clouds without an India guarantee.
_DENIED_MODEL_PREFIXES = (
    "gemini/",
    "openai/gpt",
    "azure/",
    "bedrock/",
    "groq/",
    "mistral/",
    "cohere/",
    "together_ai/",
)


class ResidencyError(RuntimeError):
    """Raised when a call would send data to an endpoint outside the allow-list."""


def host_of(url: str | None) -> str:
    if not url:
        return ""
    parsed = urlparse(url if "://" in url else f"https://{url}")
    return (parsed.hostname or "").lower()


def _is_private_host(host: str) -> bool:
    if host in ("localhost",) or host.endswith(".internal") or host.endswith(".local"):
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        # A bare service name (no dot) is a container on the private network,
        # e.g. "langfuse" or "ollama" in docker compose.
        return "." not in host
    return ip.is_private or ip.is_loopback


def host_allowed(host: str, cfg: "Settings") -> bool:
    host = (host or "").lower()
    if not host or host in DENIED_HOSTS:
        return False
    if host in INDIA_PUBLIC_HOSTS or host in cfg.residency_extra_host_set:
        return True
    return _is_private_host(host)


def assert_url_allowed(url: str, cfg: "Settings | None" = None) -> None:
    """Runtime check before an HTTP call that carries patient data."""
    if cfg is None:
        from app.core.config import settings as cfg  # noqa: PLC0415
    if not cfg.residency_india:
        return
    host = host_of(url)
    if not host_allowed(host, cfg):
        raise ResidencyError(f"endpoint host '{host}' is not on the in-India allow-list")


def vertex_models(cfg: "Settings") -> dict[str, str]:
    """Every model the Vertex provider will call, keyed by setting name."""
    from app.llm import models  # noqa: PLC0415

    return {
        "LLM_MODEL_MULTIMODAL": models.multimodal_model(cfg),
        "LLM_MODEL_REASONING": models.reasoning_model(cfg),
        "LLM_MODEL_JUDGE": models.judge_model(cfg),
        "EMBEDDING_MODEL": models.embedding_model(cfg),
    }


def _litellm_effective_region(location: str, model: str) -> str | None:
    """The region LiteLLM will really call for ``model``.

    LiteLLM silently re-routes a Vertex call to another region when its model
    map lists ``supported_regions`` that do not include the requested one.
    Returns None when LiteLLM is not importable.
    """
    try:
        from litellm.llms.vertex_ai.vertex_llm_base import VertexBase  # noqa: PLC0415
    except ImportError:  # pragma: no cover - litellm is a hard dependency
        return None
    bare = model.split("/", 1)[1] if model.startswith("vertex_ai/") else model
    return VertexBase.get_vertex_region(location, bare)


def residency_problems(cfg: "Settings") -> list[str]:
    """Every reason the configuration would send patient data outside India."""
    if not cfg.residency_india:
        return []
    problems: list[str] = []
    provider = cfg.provider_name

    if provider in ("", "stub"):
        pass
    elif provider == "vertex_ai":
        location = (cfg.vertex_location or "").strip().lower()
        if location not in INDIA_VERTEX_LOCATIONS:
            problems.append(
                f"VERTEX_LOCATION must be one of {', '.join(sorted(INDIA_VERTEX_LOCATIONS))} "
                "(the global endpoint and other regions have no India residency)"
            )
        for name, model in vertex_models(cfg).items():
            if not model.startswith("vertex_ai/"):
                problems.append(f"{name} must be a vertex_ai/ model when LLM_PROVIDER=vertex_ai")
                continue
            if location in INDIA_VERTEX_LOCATIONS:
                effective = _litellm_effective_region(location, model)
                if effective is not None and effective != location:
                    problems.append(
                        f"{name}: LiteLLM would route this model to region '{effective}', not '{location}'"
                    )
        if cfg.llm_api_base and not host_allowed(host_of(cfg.llm_api_base), cfg):
            problems.append("LLM_API_BASE points outside the in-India allow-list")
    elif provider in SELF_HOSTED_PROVIDERS:
        if not cfg.llm_api_base:
            problems.append("LLM_API_BASE must be set for a self-hosted LLM_PROVIDER")
        elif not host_allowed(host_of(cfg.llm_api_base), cfg):
            problems.append(
                "LLM_API_BASE host is not private and not in RESIDENCY_EXTRA_HOSTS"
            )
        for name, model in (
            ("LLM_MODEL_MULTIMODAL", cfg.llm_model_multimodal),
            ("LLM_MODEL_REASONING", cfg.llm_model_reasoning),
            ("LLM_MODEL_JUDGE", cfg.llm_model_judge),
            ("EMBEDDING_MODEL", cfg.embedding_model),
        ):
            if model and model.strip().lower().startswith(_DENIED_MODEL_PREFIXES):
                problems.append(f"{name} routes to a cloud provider without India residency")
    else:
        problems.append(
            f"LLM_PROVIDER '{provider}' has no India data-residency guarantee; use "
            "vertex_ai (asia-south1) or a self-hosted server"
        )

    sarvam_in_use = cfg.sarvam_configured or cfg.sarvam_vision_enabled
    if sarvam_in_use and not host_allowed(host_of(cfg.sarvam_base_url), cfg):
        problems.append("SARVAM_BASE_URL host is not on the in-India allow-list")

    if cfg.langfuse_enabled:
        host = host_of(cfg.langfuse_host)
        if not host:
            problems.append(
                "LANGFUSE_HOST must point at a self-hosted Langfuse (the SDK default is Langfuse Cloud)"
            )
        elif not host_allowed(host, cfg) or host in INDIA_PUBLIC_HOSTS:
            problems.append("LANGFUSE_HOST is not a self-hosted host on the in-India allow-list")
    return problems
