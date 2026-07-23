"""
generator/api/routes.py
Thin route handlers for the PL/SQL Code Generator REST API.

RULE: Every handler here does ONLY:
  1. Generate request_id
  2. Validate/unpack the Pydantic request
  3. Call one generation_service function
  4. Map the result (or a caught typed exception) to GenerationResponse/ErrorResponse

No generation logic, prompt construction, SQL rendering, or Groq interaction
belongs here.  If a handler body grows beyond ~30 lines of orchestration, that
is a signal that logic has leaked from the service layer — move it back.

Rate limiting via @limiter.limit() is applied to the generation endpoints
(the expensive ones that trigger real Groq API calls).  The logs endpoints
are cheap reads and are not rate-limited individually (the global slowapi
default covers them).
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Depends, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse

from generator.api.api_access_log import get_access_logger
from generator.api.exceptions import (
    GenerationNotFoundError,
    GenerationTimeoutError,
    GroqUnavailableError,
)
from generator.api.middleware import limiter, require_api_key
from generator.api.schemas import (
    ErrorResponse,
    GenerationResponse,
    HybridGenerateRequest,
    LogEntryResponse,
    OfflineGenerateRequest,
    offline_request_to_project,
)
from generator.config import load_config
from generator.db.sqlite_repository import SqliteRepository
from generator.services import generation_service

log = logging.getLogger(__name__)

router = APIRouter(tags=["generation"])


# ── Helper ────────────────────────────────────────────────────────────────────

def _get_repo() -> SqliteRepository:
    config = load_config()
    repo = SqliteRepository(config.sqlite_path)
    repo.create_schema()
    repo.seed_defaults()
    return repo


def _log_access(request: Request, request_id: str, api_key: str, status_code: int, t0: datetime) -> None:
    duration_ms = int((datetime.now(timezone.utc) - t0).total_seconds() * 1000)
    get_access_logger().log_request(
        request_id=request_id,
        endpoint=str(request.url.path),
        api_key=api_key,
        timestamp_utc=t0,
        status_code=status_code,
        duration_ms=duration_ms,
        success=(status_code < 400),
    )


def _error(request: Request, request_id: str, status: int, error: str, detail: str, api_key: str, t0: datetime) -> JSONResponse:
    _log_access(request, request_id, api_key, status, t0)
    return JSONResponse(
        status_code=status,
        content=ErrorResponse(request_id=request_id, error=error, detail=detail).model_dump(),
    )


# ── POST /generate/offline ────────────────────────────────────────────────────

@router.post(
    "/generate/offline",
    response_model=GenerationResponse,
    summary="Generate PL/SQL from offline (no-Oracle) JSON input",
    responses={
        400: {"model": ErrorResponse},
        401: {"model": ErrorResponse},
        413: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
        429: {"model": ErrorResponse},
        500: {"model": ErrorResponse},
        503: {"model": ErrorResponse},
        504: {"model": ErrorResponse},
    },
)
@limiter.limit("20/minute")
async def generate_offline_endpoint(
    request: Request,
    req: OfflineGenerateRequest,
    api_key: str = Depends(require_api_key),
):
    request_id = str(uuid.uuid4())
    request.state.request_id = request_id
    t0 = datetime.now(timezone.utc)

    try:
        project = offline_request_to_project(req)
        result = await run_in_threadpool(generation_service.generate_offline, project)
    except (GenerationTimeoutError, GroqUnavailableError):
        raise  # re-raise so registered exception handlers map to 504/503
    except Exception as exc:
        log.exception("generate_offline failed [%s]: %s", request_id, exc)
        _log_access(request, request_id, api_key, 500, t0)
        raise  # catch-all handler maps to 500

    response = GenerationResponse(
        request_id=request_id,
        status=result.generation_status,
        generated_sql=result.sql_text,
        object_name=result.object_name,
        generation_method=result.generation_method,
        rules_applied=result.rules_applied,
        failed_rules=result.failed_rules,
        log_id=result.log_id,
        generation_time_ms=result.generation_time_ms,
    )
    _log_access(request, request_id, api_key, 200, t0)
    return response


# ── POST /generate/hybrid ─────────────────────────────────────────────────────

@router.post(
    "/generate/hybrid",
    response_model=GenerationResponse,
    summary="Generate PL/SQL using DB-backed Oracle introspection",
    responses={
        400: {"model": ErrorResponse},
        401: {"model": ErrorResponse},
        413: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
        429: {"model": ErrorResponse},
        500: {"model": ErrorResponse},
        503: {"model": ErrorResponse},
        504: {"model": ErrorResponse},
    },
)
@limiter.limit("20/minute")
async def generate_hybrid_endpoint(
    request: Request,
    req: HybridGenerateRequest,
    api_key: str = Depends(require_api_key),
):
    request_id = str(uuid.uuid4())
    request.state.request_id = request_id
    t0 = datetime.now(timezone.utc)

    try:
        result = await run_in_threadpool(
            generation_service.generate_hybrid,
            req.table_name,
            req.dept_code,
            req.schema_name,
        )
    except (GenerationTimeoutError, GroqUnavailableError):
        raise
    except Exception as exc:
        log.exception("generate_hybrid failed [%s]: %s", request_id, exc)
        _log_access(request, request_id, api_key, 500, t0)
        raise

    response = GenerationResponse(
        request_id=request_id,
        status=result.generation_status,
        generated_sql=result.sql_text,
        object_name=result.object_name,
        generation_method=result.generation_method,
        rules_applied=result.rules_applied,
        failed_rules=result.failed_rules,
        log_id=result.log_id,
        generation_time_ms=result.generation_time_ms,
    )
    _log_access(request, request_id, api_key, 200, t0)
    return response


# ── GET /logs ─────────────────────────────────────────────────────────────────

@router.get(
    "/logs",
    response_model=list[LogEntryResponse],
    summary="List recent generation log entries",
    responses={401: {"model": ErrorResponse}},
)
def list_logs(
    request: Request,
    limit: int = 10,
    api_key: str = Depends(require_api_key),
):
    request_id = str(uuid.uuid4())
    request.state.request_id = request_id
    t0 = datetime.now(timezone.utc)

    repo = _get_repo()
    logs = repo.get_recent_logs(limit=limit)

    result = [
        LogEntryResponse(
            log_id=entry.log_id,
            table_name=entry.table_name,
            schema_name=entry.schema_name,
            dept_code=entry.dept_code,
            generation_method=entry.generation_method,
            generated_file=entry.generated_file,
            generation_status=entry.generation_status,
            rules_applied=entry.rules_applied,
            error_detail=entry.error_detail,
            generated_at=entry.generated_at.isoformat(),
        )
        for entry in logs
    ]
    _log_access(request, request_id, api_key, 200, t0)
    return result


# ── GET /logs/{log_id}/download ───────────────────────────────────────────────

@router.get(
    "/logs/{log_id}/download",
    summary="Download the generated .sql file for a log entry",
    response_class=FileResponse,
    responses={
        200: {
            "content": {"text/sql": {}},
            "description": "The generated .sql file",
        },
        401: {"model": ErrorResponse},
        404: {"model": ErrorResponse},
    },
)
def download_log(
    request: Request,
    log_id: int,
    api_key: str = Depends(require_api_key),
):
    request_id = str(uuid.uuid4())
    request.state.request_id = request_id
    t0 = datetime.now(timezone.utc)

    repo = _get_repo()
    logs = repo.get_recent_logs(limit=9999)
    entry = next((e for e in logs if e.log_id == log_id), None)

    if entry is None:
        _log_access(request, request_id, api_key, 404, t0)
        raise GenerationNotFoundError(f"No log entry found with log_id={log_id}.")

    file_path = Path(entry.generated_file)
    if not file_path.exists():
        _log_access(request, request_id, api_key, 404, t0)
        raise GenerationNotFoundError(
            f"Log entry {log_id} exists but the generated file is missing from disk: {file_path}"
        )

    filename = file_path.name
    _log_access(request, request_id, api_key, 200, t0)
    return FileResponse(
        path=str(file_path),
        media_type="text/sql",
        filename=filename,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
