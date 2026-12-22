"""Pure-ASGI middleware: request context and access log, body-size cap, CSRF.

Pure ASGI (not ``BaseHTTPMiddleware``) so streaming responses and background
tasks are unaffected and the body can be counted as it arrives.
"""

from __future__ import annotations

import json
import re
import time
import uuid
from http.cookies import SimpleCookie
from typing import Any, Awaitable, Callable

import structlog

from app.core.config import settings
from app.core.request_context import (
    RequestContext,
    reset_request_context,
    set_request_context,
)
from app.core.tokens import (
    ACCESS_COOKIE,
    CSRF_COOKIE,
    CSRF_HEADER,
    REFRESH_COOKIE,
    TYP_ACCESS,
    TYP_REFRESH,
    TokenError,
    csrf_token_valid,
    decode_token,
)

Scope = dict[str, Any]
Receive = Callable[[], Awaitable[dict[str, Any]]]
Send = Callable[[dict[str, Any]], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]

_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._-]{8,64}$")
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS", "TRACE"})


def _headers(scope: Scope) -> dict[str, str]:
    return {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}


def _cookies(headers: dict[str, str]) -> dict[str, str]:
    raw = headers.get("cookie")
    if not raw:
        return {}
    jar = SimpleCookie()
    try:
        jar.load(raw)
    except Exception:  # noqa: BLE001 - malformed cookie header
        return {}
    return {k: m.value for k, m in jar.items()}


async def _send_json(send: Send, status: int, body: dict[str, Any], headers: list[tuple[bytes, bytes]] | None = None) -> None:
    payload = json.dumps(body).encode("utf-8")
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(payload)).encode()),
                *(headers or []),
            ],
        }
    )
    await send({"type": "http.response.body", "body": payload})


class RequestContextMiddleware:
    """Request id, per-request context, security headers and an access log.

    The access log records the *route template* (``/patients/{patient_id}``),
    never the raw path or query string, which can carry ABHA ids.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = _headers(scope)
        incoming = headers.get("x-request-id", "")
        request_id = incoming if _REQUEST_ID_RE.match(incoming) else uuid.uuid4().hex
        client = scope.get("client")
        ctx = RequestContext(
            request_id=request_id,
            client_ip=(client[0] if client else None),
            user_agent=(headers.get("user-agent") or "")[:256] or None,
        )
        token = set_request_context(ctx)
        structlog.contextvars.bind_contextvars(request_id=request_id)
        started = time.perf_counter()
        status_holder = {"status": 500}

        async def _send(message: dict[str, Any]) -> None:
            if message["type"] == "http.response.start":
                status_holder["status"] = message["status"]
                extra = [
                    (b"x-request-id", request_id.encode()),
                    (b"x-content-type-options", b"nosniff"),
                    (b"cache-control", b"no-store"),
                    (b"referrer-policy", b"no-referrer"),
                ]
                existing = {k.lower() for k, _ in message.get("headers", [])}
                message["headers"] = list(message.get("headers", [])) + [
                    h for h in extra if h[0] not in existing
                ]
            await send(message)

        try:
            await self.app(scope, receive, _send)
        finally:
            route = scope.get("route")
            structlog.get_logger("docmate.access").info(
                "request",
                method=scope.get("method"),
                route=getattr(route, "path", None) or "unmatched",
                status=status_holder["status"],
                duration_ms=round((time.perf_counter() - started) * 1000, 1),
            )
            structlog.contextvars.unbind_contextvars("request_id")
            reset_request_context(token)


class BodySizeLimitMiddleware:
    """Refuse request bodies over the cap with 413, while streaming.

    Upload routes get ``MAX_UPLOAD_MB`` plus 1 MB for multipart framing; all
    other routes get ``MAX_REQUEST_MB``. ``Content-Length`` is checked first,
    then the received bytes are counted, so a chunked upload cannot slip by.
    """

    UPLOAD_PATHS = (re.compile(r"^/documents/?$"), re.compile(r"^/voice/transcribe/?$"), re.compile(r"^/patients/[^/]+/consult/?$"))

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    def _limit_for(self, path: str) -> int:
        if any(p.match(path) for p in self.UPLOAD_PATHS):
            return (settings.max_upload_mb + 1) * 1024 * 1024
        return settings.max_request_mb * 1024 * 1024

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope.get("method") in SAFE_METHODS:
            await self.app(scope, receive, send)
            return
        limit = self._limit_for(scope.get("path", ""))
        declared = _headers(scope).get("content-length")
        if declared is not None:
            try:
                if int(declared) > limit:
                    await _send_json(send, 413, _too_large(limit))
                    return
            except ValueError:
                await _send_json(send, 400, {"detail": {"code": "bad_request", "message": "Invalid Content-Length"}})
                return

        received = 0
        response_started = False

        async def _receive() -> dict[str, Any]:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit:
                    raise _BodyTooLarge()
            return message

        async def _send(message: dict[str, Any]) -> None:
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
            await send(message)

        try:
            await self.app(scope, _receive, _send)
        except _BodyTooLarge:
            if not response_started:
                await _send_json(send, 413, _too_large(limit))


class _BodyTooLarge(Exception):
    pass


def _too_large(limit: int) -> dict[str, Any]:
    return {
        "detail": {
            "code": "request_too_large",
            "message": f"Request body exceeds {limit // (1024 * 1024)} MB",
        }
    }


class CSRFMiddleware:
    """Signed double-submit CSRF check for cookie-authenticated requests.

    Applies to unsafe methods that carry a session cookie and no
    ``Authorization`` header. The ``X-CSRF-Token`` header must equal the
    ``dm_csrf`` cookie, and the token's HMAC must bind it to the session id in
    the (verified) access or refresh cookie. Bearer-authenticated requests are
    exempt: browsers never attach that header cross-site.
    """

    EXEMPT_PATHS = frozenset({"/auth/login"})

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope.get("method") in SAFE_METHODS:
            await self.app(scope, receive, send)
            return
        headers = _headers(scope)
        if scope.get("path") in self.EXEMPT_PATHS:
            # No session exists yet, so there is no token to check. The login
            # route also accepts a form post, which a page on another site can
            # send, so refuse a browser request from another site (login CSRF).
            if not _login_origin_ok(headers):
                await _send_json(send, 403, _CSRF_FAILED)
                return
            await self.app(scope, receive, send)
            return
        if headers.get("authorization", "").lower().startswith("bearer "):
            await self.app(scope, receive, send)
            return
        cookies = _cookies(headers)
        if ACCESS_COOKIE not in cookies and REFRESH_COOKIE not in cookies:
            await self.app(scope, receive, send)
            return
        sent = headers.get(CSRF_HEADER)
        cookie = cookies.get(CSRF_COOKIE)
        ok = bool(sent and cookie) and _const_eq(sent, cookie)
        if ok:
            sid = _session_id_from_cookies(cookies)
            ok = csrf_token_valid(sent, sid)
        if not ok:
            await _send_json(send, 403, _CSRF_FAILED)
            return
        await self.app(scope, receive, send)


def _login_origin_ok(headers: dict[str, str]) -> bool:
    """May this request sign in? (OWASP CSRF cheat sheet: Fetch Metadata and
    standard-header checks.)

    * An ``Origin`` listed in ``CORS_ORIGINS`` is ours.
    * ``Sec-Fetch-Site: same-origin`` is set by the browser itself (page
      script cannot forge it), so a same-origin call through a dev proxy
      whose origin is not listed still works.
    * Scripts and API clients send neither header and are unaffected.
    * Anything else that names an origin, or says ``cross-site`` /
      ``same-site``, is refused.
    """
    origin = headers.get("origin")
    site = headers.get("sec-fetch-site")
    if origin is not None and origin in settings.cors_origins_list:
        return True
    if site == "same-origin":
        return True
    return origin is None and site in (None, "none")


_CSRF_FAILED = {"detail": {"code": "csrf_failed", "message": "Missing or invalid CSRF token"}}


def _const_eq(a: str, b: str) -> bool:
    import hmac

    return hmac.compare_digest(a.encode(), b.encode())


def _session_id_from_cookies(cookies: dict[str, str]) -> str | None:
    for name, typ in ((ACCESS_COOKIE, TYP_ACCESS), (REFRESH_COOKIE, TYP_REFRESH)):
        raw = cookies.get(name)
        if not raw:
            continue
        try:
            claims = decode_token(raw, typ=typ, verify_exp=False)
        except TokenError:
            continue
        if claims.get("sid"):
            return str(claims["sid"])
    return None
