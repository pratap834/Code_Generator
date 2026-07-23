"""
generator/api/middleware.py
API-boundary safety: authentication dependency and body-size guard.

Design:
- API key auth is a FastAPI dependency (not an ASGI middleware) so it has
  access to the request_id and can return an ErrorResponse with it, rather
  than a bare HTTP exception with no traceability.
- Body-size limiting IS an ASGI middleware because it must fire before FastAPI
  even tries to parse the body — we want 413 before Pydantic validation runs.
- Rate limiting uses slowapi, configured here and attached to the app in app.py.

Rate limit: 20 requests/minute per API key.  APEX pages don't call this API
in tight loops under normal operation; this limit is purely to prevent a
misconfigured APEX background process from running up Groq usage costs.
"""

from __future__ import annotations

import logging
import os
import time
from typing import Optional

from fastapi import Header, Request
from fastapi.responses import JSONResponse
from slowapi import Limiter
from slowapi.util import get_remote_address

from generator.api.exceptions import AuthenticationError, RequestBodyTooLargeError

log = logging.getLogger(__name__)

# ── Rate limiter ──────────────────────────────────────────────────────────────
# Key function: rate-limit per API key value (not per IP) so a shared egress
# IP doesn't accidentally rate-limit multiple legitimate callers.
# Falls back to remote address when the header is absent (will hit 401 anyway).

def _key_from_api_key_header(request: Request) -> str:
    return request.headers.get("X-API-Key", get_remote_address(request))


limiter = Limiter(key_func=_key_from_api_key_header, default_limits=["20/minute"])


# ── API key authentication dependency ─────────────────────────────────────────

def require_api_key(x_api_key: Optional[str] = Header(default=None)) -> str:
    """
    FastAPI dependency injected into every protected route.
    Returns the raw key on success (for the access logger to mask+record).
    Raises AuthenticationError (→ 401) if the header is absent or wrong.

    The configured key is read fresh from the environment on each call so
    key rotation takes effect without a server restart.
    The key itself is NEVER logged — only used for comparison.
    """
    expected = os.environ.get("GENERATOR_API_KEY", "")
    if not expected:
        log.error(
            "GENERATOR_API_KEY is not set — all API requests will be rejected. "
            "Set this environment variable to enable authentication."
        )
        raise AuthenticationError("API authentication is not configured on the server.")

    if not x_api_key:
        raise AuthenticationError("Missing X-API-Key header.")

    # Constant-time comparison to avoid timing attacks on the key value.
    import hmac
    if not hmac.compare_digest(x_api_key, expected):
        raise AuthenticationError("Invalid API key.")

    return x_api_key


# ── Body-size ASGI middleware ─────────────────────────────────────────────────

MAX_BODY_BYTES = 1 * 1024 * 1024  # 1 MB


class LimitBodySizeMiddleware:
    """
    ASGI middleware that rejects oversized request bodies with HTTP 413
    BEFORE FastAPI reads or parses the body.

    Checks Content-Length header first (fast path); if absent, reads the
    body in chunks and aborts as soon as the limit is exceeded.
    """

    def __init__(self, app, max_bytes: int = MAX_BODY_BYTES) -> None:
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        # Fast path: trust Content-Length if present.
        headers = dict(scope.get("headers", []))
        content_length_raw = headers.get(b"content-length")
        if content_length_raw is not None:
            try:
                if int(content_length_raw) > self.max_bytes:
                    await self._reject_413(send)
                    return
            except ValueError:
                pass

        # Slow path: count bytes as they arrive.
        total = 0
        body_chunks: list[bytes] = []
        initial_messages: list = []

        async def checked_receive():
            nonlocal total
            message = await receive()
            if message["type"] == "http.request":
                chunk = message.get("body", b"")
                total += len(chunk)
                if total > self.max_bytes:
                    raise RequestBodyTooLargeError(
                        f"Request body exceeds {self.max_bytes} bytes."
                    )
            return message

        try:
            await self.app(scope, checked_receive, send)
        except RequestBodyTooLargeError:
            await self._reject_413(send)

    @staticmethod
    async def _reject_413(send) -> None:
        import json
        body = json.dumps(
            {
                "request_id": "unknown",
                "error": "REQUEST_TOO_LARGE",
                "detail": f"Request body exceeds the maximum allowed size ({MAX_BODY_BYTES // 1024} KB).",
            }
        ).encode()
        await send(
            {
                "type": "http.response.start",
                "status": 413,
                "headers": [
                    [b"content-type", b"application/json"],
                    [b"content-length", str(len(body)).encode()],
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})
