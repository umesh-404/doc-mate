"""Langfuse tracing through LiteLLM callbacks, with PHI redaction.

When ``LANGFUSE_PUBLIC_KEY`` and ``LANGFUSE_SECRET_KEY`` are set (and
``LANGFUSE_HOST`` points at the self-hosted instance; the residency guard
refuses Langfuse Cloud), LiteLLM's ``langfuse`` callback is registered for
success and failure events. LiteLLM's ``langfuse`` integration needs the
``langfuse`` Python SDK >= 4.7 and < 5 (``MINIMUM_LANGFUSE_VERSION`` in
``litellm/integrations/langfuse/langfuse.py``).

Prompts and completions contain patient data, so by default
``litellm.turn_off_message_logging`` is set: LiteLLM replaces messages and
responses with a redaction marker before any callback sees them, and the
trace carries metadata only (model, latency, token counts, cost, purpose and
record ids). ``LANGFUSE_CAPTURE_CONTENT=true`` turns content capture on; do
that only on a Langfuse instance that is itself inside the residency and
access boundary.

LiteLLM's own debug logging is kept off for the same reason.
"""

from __future__ import annotations

import logging
import os

from app.core.config import settings

logger = logging.getLogger("docmate.llm.observability")

_configured: tuple | None = None


def configure(force: bool = False) -> bool:
    """Apply the callback and redaction settings to LiteLLM. Idempotent."""
    global _configured
    state = (
        settings.langfuse_enabled,
        settings.langfuse_capture_content,
        settings.langfuse_host,
    )
    if _configured == state and not force:
        return settings.langfuse_enabled
    import litellm  # noqa: PLC0415 - provider SDK confined to app/llm

    litellm.suppress_debug_info = True
    litellm.set_verbose = False
    # Redaction is on unless content capture was asked for explicitly.
    litellm.turn_off_message_logging = not settings.langfuse_capture_content
    for hook in (litellm.success_callback, litellm.failure_callback):
        while "langfuse" in hook:
            hook.remove("langfuse")
    if settings.langfuse_enabled:
        # The LiteLLM integration reads these from the environment.
        os.environ["LANGFUSE_PUBLIC_KEY"] = settings.langfuse_public_key or ""
        os.environ["LANGFUSE_SECRET_KEY"] = settings.langfuse_secret_key or ""
        if settings.langfuse_host:
            os.environ["LANGFUSE_HOST"] = settings.langfuse_host
        litellm.success_callback.append("langfuse")
        litellm.failure_callback.append("langfuse")
        logger.info(
            "langfuse tracing on (content capture %s)",
            "on" if settings.langfuse_capture_content else "off",
        )
    _configured = state
    return settings.langfuse_enabled


def metadata(purpose: str, **ids: object) -> dict:
    """Per-call metadata: a trace name plus record ids, never content."""
    clean = {k: str(v) for k, v in ids.items() if v is not None}
    return {
        "generation_name": f"docmate.{purpose}",
        "trace_name": f"docmate.{purpose}",
        "tags": ["docmate", purpose],
        "trace_metadata": clean,
    }
