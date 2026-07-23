"""
generator/api/app.py
FastAPI application instance for the PL/SQL Code Generator REST API.

Mounts all routes under /api/v1 (versioned from day one — adding /api/v2
alongside never modifies existing /api/v1 response shapes).

Registers:
  - CORS middleware (permissive for v1 — allows browser frontends without
    additional config, harmless for the APEX use-case)
  - LimitBodySizeMiddleware (413 before Pydantic even sees the body)
  - slowapi rate limiter (20 req/min per API key)
  - Exception handlers for every typed exception in exceptions.py plus
    FastAPI's own validation / JSON parse errors, ensuring all non-200
    responses follow the ErrorResponse schema (request_id, error, detail)

Health check endpoint lives here (not in routes.py) because it has no
dependency on the generation service and must work even when the service
layer is unhealthy.
"""

from __future__ import annotations

import logging
import os
import uuid
from pathlib import Path

# Load .env file so GENERATOR_API_KEY, GROQ_API_KEY etc. are available via os.environ.
# Must happen before any module that reads environment variables is imported.
try:
    from dotenv import load_dotenv
    _env_file = Path(__file__).parent.parent.parent / ".env"
    load_dotenv(_env_file, override=False)  # override=False: OS env takes precedence
except ImportError:
    pass  # python-dotenv not installed; rely on OS env vars only

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from slowapi.middleware import SlowAPIMiddleware

from generator.api.exceptions import (
    AuthenticationError,
    GenerationNotFoundError,
    GenerationTimeoutError,
    GroqUnavailableError,
    RequestBodyTooLargeError,
)
from generator.api.middleware import LimitBodySizeMiddleware, limiter
from generator.api.schemas import ErrorResponse

log = logging.getLogger(__name__)

# API version — included in health check and used as the route prefix.
_API_VERSION = "1.0.0"
_API_PREFIX = "/api/v1"

# ── App instance ──────────────────────────────────────────────────────────────

app = FastAPI(
    title="PL/SQL Code Generator API",
    description=(
        "REST API for the PL/SQL Code Generator. "
        "Exposes generate-offline and generate-hybrid as synchronous endpoints "
        "callable from Oracle APEX via APEX_WEB_SERVICE.MAKE_REST_REQUEST."
    ),
    version=_API_VERSION,
    docs_url="/docs",
    redoc_url="/redoc",
    openapi_url="/openapi.json",
)

# ── Attach rate limiter state ─────────────────────────────────────────────────
app.state.limiter = limiter

# ── Middleware (order matters: outermost = first to see the request) ──────────

# 1. Body size cap — must be the outermost middleware so it fires before CORS
#    and FastAPI body parsing.
app.add_middleware(LimitBodySizeMiddleware)  # type: ignore[arg-type]

# 2. CORS — permissive for v1; harmless for APEX, useful for browser frontends.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

# 3. slowapi rate-limit middleware — must be added AFTER CORS so the limiter
#    sees the real request, and AFTER body-size so oversized bodies get 413
#    before the rate counter is decremented.
app.add_middleware(SlowAPIMiddleware)


# ── Exception handlers ────────────────────────────────────────────────────────

def _request_id_from_state(request: Request) -> str:
    """Extract request_id if the route handler stored it, else generate one."""
    return getattr(request.state, "request_id", str(uuid.uuid4()))


def _error_response(request: Request, status: int, error: str, detail: str) -> JSONResponse:
    body = ErrorResponse(
        request_id=_request_id_from_state(request),
        error=error,
        detail=detail,
    ).model_dump()
    return JSONResponse(status_code=status, content=body)


@app.exception_handler(AuthenticationError)
async def auth_error_handler(request: Request, exc: AuthenticationError) -> JSONResponse:
    return _error_response(request, 401, "UNAUTHORIZED", exc.message)


@app.exception_handler(GenerationTimeoutError)
async def timeout_handler(request: Request, exc: GenerationTimeoutError) -> JSONResponse:
    log.error("Generation timeout [%s]: %s", _request_id_from_state(request), exc.message)
    return _error_response(request, 504, "GENERATION_TIMEOUT", exc.message)


@app.exception_handler(GroqUnavailableError)
async def groq_unavailable_handler(request: Request, exc: GroqUnavailableError) -> JSONResponse:
    log.error("Groq unavailable [%s]: %s", _request_id_from_state(request), exc.message)
    return _error_response(request, 503, "GROQ_UNAVAILABLE", exc.message)


@app.exception_handler(GenerationNotFoundError)
async def not_found_handler(request: Request, exc: GenerationNotFoundError) -> JSONResponse:
    return _error_response(request, 404, "NOT_FOUND", exc.message)


@app.exception_handler(RequestBodyTooLargeError)
async def too_large_handler(request: Request, exc: RequestBodyTooLargeError) -> JSONResponse:
    return _error_response(request, 413, "REQUEST_TOO_LARGE", exc.message)


@app.exception_handler(RateLimitExceeded)
async def rate_limit_handler(request: Request, exc: RateLimitExceeded) -> JSONResponse:
    return _error_response(
        request, 429, "RATE_LIMITED",
        "Too many requests. The API key has exceeded its rate limit. "
        "Wait a moment before retrying."
    )


@app.exception_handler(RequestValidationError)
async def validation_error_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    # FastAPI wraps both malformed JSON bodies and schema validation failures
    # as RequestValidationError.  Distinguish them:
    # - If the error type is 'json_invalid', the body is not parseable JSON → 400
    # - If the error is a Pydantic field validation failure → 422
    errors = exc.errors()
    is_json_parse_error = any(e.get("type") == "json_invalid" for e in errors)
    if is_json_parse_error:
        return _error_response(
            request, 400, "INVALID_JSON",
            "Request body is not valid JSON. Ensure the Content-Type is application/json "
            "and the body is well-formed."
        )
    # Schema/field validation failure
    details = "; ".join(
        f"{' -> '.join(str(loc) for loc in e['loc'])}: {e['msg']}"
        for e in errors
    )
    return _error_response(request, 422, "VALIDATION_ERROR", details)


@app.exception_handler(StarletteHTTPException)
async def http_exception_handler(request: Request, exc: StarletteHTTPException) -> JSONResponse:
    # Catch-all for FastAPI's own HTTP exceptions (e.g. 404 from router
    # "path not found", 405 method not allowed).
    return _error_response(request, exc.status_code, "HTTP_ERROR", str(exc.detail))


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    request_id = _request_id_from_state(request)
    # Full detail stays server-side — response contains only generic message.
    log.exception("Unhandled exception [request_id=%s]: %s", request_id, exc)
    return _error_response(
        request, 500, "INTERNAL_ERROR",
        "An unexpected error occurred. Check server logs for details. "
        f"Reference: {request_id}"
    )


# ── Health check ──────────────────────────────────────────────────────────────

@app.get(
    f"{_API_PREFIX}/health",
    summary="Health check",
    tags=["ops"],
    response_description="Service health status",
)
async def health_check() -> dict:
    """
    Returns enough information for APEX (or any operator) to diagnose a broken
    deployment without digging through server logs.

    - groq: 'configured' if GROQ_API_KEY is set (not whether Groq is reachable
      — making a live network call here would make health checks slow and
      introduce a dependency on Groq uptime for the health endpoint itself)
    - database: 'connected' if SQLite control store opens successfully
    """
    groq_status = "configured" if os.environ.get("GROQ_API_KEY") or _groq_key_from_env_file() else "not_configured"
    db_status = _check_db()

    return {
        "status": "healthy" if db_status == "connected" else "degraded",
        "version": _API_VERSION,
        "groq": groq_status,
        "database": db_status,
    }


def _groq_key_from_env_file() -> bool:
    """Check .env file for Groq key without loading the full config (avoid side effects)."""
    try:
        from generator.config import load_config
        cfg = load_config()
        return bool(cfg.groq_api_key)
    except Exception:
        return False


def _check_db() -> str:
    """Try to open the SQLite control store. Returns 'connected' or 'error: <reason>'."""
    try:
        from generator.config import load_config
        from generator.db.sqlite_repository import SqliteRepository
        cfg = load_config()
        repo = SqliteRepository(cfg.sqlite_path)
        repo.create_schema()
        repo.seed_defaults()
        return "connected"
    except Exception as exc:
        log.warning("Health check: DB connection failed: %s", exc)
        return f"error: {exc}"


# ── Mount routes ──────────────────────────────────────────────────────────────
# Imported after app is created to avoid circular imports.
from generator.api.routes import router  # noqa: E402

app.include_router(router, prefix=_API_PREFIX)
