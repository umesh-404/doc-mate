"""Per-request context (request id, client address) for audit rows and logs.

Set by :class:`app.core.middleware.RequestContextMiddleware`; read anywhere
without threading a ``Request`` through domain code. Values are ``None``
outside a request (CLI, workers, tests calling domain functions directly).
"""

from __future__ import annotations

from contextvars import ContextVar
from dataclasses import dataclass


@dataclass(frozen=True)
class RequestContext:
    request_id: str | None = None
    client_ip: str | None = None
    user_agent: str | None = None


#: What code outside a request sees. The dataclass is frozen, so sharing one
#: instance is safe; the ContextVar itself defaults to ``None``.
_EMPTY = RequestContext()

_current: ContextVar[RequestContext | None] = ContextVar(
    "docmate_request_context", default=None
)


def get_request_context() -> RequestContext:
    return _current.get() or _EMPTY


def set_request_context(ctx: RequestContext):
    return _current.set(ctx)


def reset_request_context(token) -> None:
    _current.reset(token)
