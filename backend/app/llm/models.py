"""Model ids per provider, with the defaults the docs recommend.

Vertex defaults (verified 22 Dec 2026, see docs/LLM.md): ``gemini-3.5-flash``
and ``gemini-3.5-flash-lite`` are the Gemini models listed for ML processing
in asia-south1; ``gemini-2.5-flash`` was retired on 20 Oct 2026 and Gemini
3.6+ Flash is not offered in the India region. ``gemini-embedding-001`` with
``output_dimensionality`` = EMBEDDING_DIM.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:  # pragma: no cover
    from app.core.config import Settings

VERTEX_DEFAULTS = {
    "multimodal": "vertex_ai/gemini-3.5-flash",
    "reasoning": "vertex_ai/gemini-3.5-flash",
    "judge": "vertex_ai/gemini-3.5-flash-lite",
    "embedding": "vertex_ai/gemini-embedding-001",
}


def _resolve(cfg: "Settings", value: str | None, role: str) -> str:
    value = (value or "").strip()
    if cfg.provider_name == "vertex_ai":
        if not value:
            return VERTEX_DEFAULTS[role]
        # A bare id ("gemini-3.5-flash") means the Vertex route.
        return value if "/" in value else f"vertex_ai/{value}"
    return value


def multimodal_model(cfg: "Settings") -> str:
    return _resolve(cfg, cfg.llm_model_multimodal, "multimodal")


def reasoning_model(cfg: "Settings") -> str:
    return _resolve(cfg, cfg.llm_model_reasoning, "reasoning")


def judge_model(cfg: "Settings") -> str:
    return _resolve(cfg, cfg.llm_model_judge or None, "judge") or reasoning_model(cfg)


def embedding_model(cfg: "Settings") -> str:
    return _resolve(cfg, cfg.embedding_model, "embedding")
