"""
generator/services/generation_service.py
Shared orchestration layer — the single code path for "turn input into SQL".

Both CLI commands and API route handlers call this module.  Neither the CLI
nor any route handler instantiates TemplateEngine, HybridGenerator, or
LLMBridge directly — all of that lives here.

Public interface:
    generate_offline(project: OfflineProjectInput) -> GenerationResult
    generate_hybrid(table_name, dept_code, schema_name=None) -> GenerationResult

Both functions:
  - Wrap the generation call in a wall-clock timer → populate generation_time_ms
  - Call repo.log_generation() and capture the returned log_id
  - Enforce a 90-second hard timeout on the LLM portion using a thread pool
    future — if exceeded, raise GenerationTimeoutError (→ HTTP 504)
  - Map Groq network errors to GroqUnavailableError (→ HTTP 503)
  - Let all other exceptions propagate as-is (the API layer catches Exception
    and returns HTTP 500; the CLI lets Click handle it)

GenerationResult is a plain dataclass — no FastAPI or Pydantic dependency here
so the service layer remains usable from the CLI with zero API deps installed.
"""

from __future__ import annotations

import concurrent.futures
import logging
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import httpx  # already a project dep — used to detect Groq network errors

from generator.api.exceptions import GenerationTimeoutError, GroqUnavailableError
from generator.config import load_config
from generator.db.sqlite_repository import SqliteRepository
from generator.engine.hybrid_generator import HybridGenerator, HybridGenerationResult
from generator.engine.template_engine import TemplateEngine
from generator.llm.bridge import LLMBridge
from generator.models import BusinessRule, GeneratedCodeLog, TableMetadata
from generator.offline_input import OfflineProjectInput

log = logging.getLogger(__name__)

# Wall-clock timeout for the entire generation call (both offline and hybrid).
# If the LLM hangs (Groq returns nothing within groq_timeout_s per call, but
# the bridge retries up to groq_max_retries times), the cumulative time could
# easily exceed APEX's own web-service timeout.  This caps the total.
_GENERATION_TIMEOUT_S = 90


@dataclass
class GenerationResult:
    """
    Outcome of a single generation run.  Returned by both generate_offline()
    and generate_hybrid().  All fields are populated before returning — the
    caller (CLI or API route) does not need to inspect the repository.
    """

    sql_text: str                # Full content of the primary generated .sql file
    output_path: str             # Filesystem path to the written .sql file
    object_name: str             # Oracle object name (e.g. "PRC_EMPLOYEES_VAL_HR")
    generation_method: str       # 'TEMPLATE' | 'HYBRID'
    generation_status: str       # 'SUCCESS' | 'PARTIAL' | 'FAILED'
    rules_applied: list[int] = field(default_factory=list)
    failed_rules: list[int] = field(default_factory=list)
    log_id: int = 0              # ID from generated_code_log (populated by service)
    generation_time_ms: int = 0  # Wall-clock time for the generation call (ms)


# ── Internal helpers ──────────────────────────────────────────────────────────

def _resolver_from_rule_related_tables(rule: BusinessRule, table_meta: TableMetadata) -> list[str]:
    """Shared lookup resolver — reads rule.related_tables, same as cli.py."""
    return rule.related_tables_list


def _build_repo(config) -> SqliteRepository:
    repo = SqliteRepository(config.sqlite_path)
    repo.create_schema()
    repo.seed_defaults()
    return repo


def _run_with_timeout(fn, *args, **kwargs):
    """
    Run fn(*args, **kwargs) in a thread with a hard 90-second wall-clock cap.
    Raises GenerationTimeoutError if the call does not complete in time.
    """
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(fn, *args, **kwargs)
        try:
            return future.result(timeout=_GENERATION_TIMEOUT_S)
        except concurrent.futures.TimeoutError:
            raise GenerationTimeoutError(
                f"Generation did not complete within {_GENERATION_TIMEOUT_S} seconds. "
                "The Groq API may be slow or unresponsive. "
                "Retry the request or try again later."
            )


def _wrap_groq_errors(exc: Exception) -> None:
    """
    Re-raise httpx network errors as GroqUnavailableError so the API layer
    can return 503 (Groq down) vs 504 (our timeout).
    All other exceptions propagate unchanged.
    """
    if isinstance(exc, (httpx.ConnectError, httpx.RemoteProtocolError)):
        raise GroqUnavailableError(
            f"Could not connect to Groq API: {exc}. "
            "The service may be temporarily unavailable."
        ) from exc
    if isinstance(exc, httpx.HTTPStatusError):
        status = exc.response.status_code
        if status in (500, 502, 503, 504):
            raise GroqUnavailableError(
                f"Groq API returned HTTP {status}. "
                "The service may be temporarily unavailable."
            ) from exc
    # Let everything else propagate — the API's catch-all handler maps it to 500.


# ── Public API ────────────────────────────────────────────────────────────────

def generate_offline(project: OfflineProjectInput) -> GenerationResult:
    """
    Given an already-built OfflineProjectInput (no Oracle DB needed), run
    the template + hybrid generation pipeline and return a GenerationResult.

    The primary artifact is the hybrid .sql file (validation procedure with
    LLM-generated freeform rule fragments merged in).  CRUD package and audit
    trigger are also written to disk as a side-effect (same behaviour as the
    CLI generate-offline command).

    SQLite note: repo is created INSIDE the worker thread (_do_generate_offline)
    to avoid the 'SQLite objects created in a thread can only be used in that
    same thread' error that occurs when a connection created in the main thread
    is passed into a ThreadPoolExecutor worker.
    """
    config = load_config()
    t0 = time.perf_counter()

    try:
        result: HybridGenerationResult = _run_with_timeout(
            _do_generate_offline, config, project
        )
    except GenerationTimeoutError:
        raise
    except Exception as exc:
        _wrap_groq_errors(exc)
        raise

    elapsed_ms = int((time.perf_counter() - t0) * 1000)

    # Log the generation result.  We create a fresh repo here in the calling
    # thread (safe — this is a new connection, not the one used in the worker).
    repo = _build_repo(config)
    dept_code = (
        project.structured_rules[0].dept_code
        if project.structured_rules
        else (project.freeform_rules[0].dept_code if project.freeform_rules else "UNKNOWN")
    )
    log_entry = GeneratedCodeLog(
        log_id=None,
        table_name=project.table_metadata.table_name,
        schema_name=project.table_metadata.schema_name,
        dept_code=dept_code,
        generation_method="HYBRID",
        generated_file=str(result.output_path),
        generation_status=result.generation_status,
        rules_applied=",".join(str(r) for r in result.rules_applied),
        error_detail=(",".join(str(r) for r in result.failed_rules) or None),
    )
    log_id = repo.log_generation(log_entry)

    sql_text = Path(result.output_path).read_text(encoding="utf-8")

    return GenerationResult(
        sql_text=sql_text,
        output_path=str(result.output_path),
        object_name=_object_name_from_path(result.output_path),
        generation_method="HYBRID",
        generation_status=result.generation_status,
        rules_applied=result.rules_applied,
        failed_rules=result.failed_rules,
        log_id=log_id,
        generation_time_ms=elapsed_ms,
    )


def generate_hybrid(
    table_name: str,
    dept_code: str,
    schema_name: Optional[str] = None,
) -> GenerationResult:
    """
    DB-backed generation path (requires Oracle DB connection for introspection).
    Runs HybridGenerator.generate_hybrid() and returns a GenerationResult.
    repo/llm created inside the worker thread for SQLite thread-safety.
    """
    config = load_config()
    t0 = time.perf_counter()

    try:
        output_path_str, hybrid_result = _run_with_timeout(
            _do_generate_hybrid, config, table_name, dept_code, schema_name
        )
    except GenerationTimeoutError:
        raise
    except Exception as exc:
        _wrap_groq_errors(exc)
        raise

    elapsed_ms = int((time.perf_counter() - t0) * 1000)

    # HybridGenerator.generate_hybrid() already calls repo.log_generation()
    # internally. We create a fresh repo here (main thread) to fetch the log_id.
    repo = _build_repo(config)
    recent = repo.get_recent_logs(limit=1)
    log_id = recent[0].log_id if recent else 0

    sql_text = Path(output_path_str).read_text(encoding="utf-8")

    return GenerationResult(
        sql_text=sql_text,
        output_path=output_path_str,
        object_name=_object_name_from_path(Path(output_path_str)),
        generation_method="HYBRID",
        generation_status=hybrid_result.generation_status,
        rules_applied=hybrid_result.rules_applied,
        failed_rules=hybrid_result.failed_rules,
        log_id=log_id,
        generation_time_ms=elapsed_ms,
    )


# ── Worker functions (run inside thread pool) ─────────────────────────────────

def _do_generate_offline(config, project: OfflineProjectInput) -> HybridGenerationResult:
    """
    Synchronous generation — called inside the ThreadPoolExecutor so the
    90-second timeout future can cancel it (by abandoning the thread).

    Creates its own repo and llm inside the thread (SQLite thread-safety).
    Also writes CRUD package and audit trigger as side-effects.
    """
    # Create repo and llm INSIDE the thread — SQLite connections cannot cross
    # thread boundaries, so we must not pass a pre-created repo from the caller.
    repo = _build_repo(config)
    llm = LLMBridge(config)

    template = TemplateEngine(config, repo, None)

    # Side-effect artifacts (written to disk, not returned in GenerationResult)
    template.generate_crud_package_from_metadata(
        project.table_metadata, project.table_metadata.schema_name
    )
    template.generate_trigger_from_metadata(
        project.table_metadata, project.table_metadata.schema_name
    )

    hybrid = HybridGenerator(
        config,
        repo,
        llm,
        None,
        None,
        allowed_lookup_tables_resolver=_resolver_from_rule_related_tables,
    )

    # render_hybrid_from_metadata returns HybridGenerationResult with sql_text
    # and output_path — the service layer uses this directly.
    result = hybrid.render_hybrid_from_metadata(
        project.table_metadata,
        project.table_metadata.schema_name,
        structured_rules=project.structured_rules,
        freeform_rules=project.freeform_rules,
    )
    return result


def _do_generate_hybrid(config, table_name, dept_code, schema_name):
    """
    DB-backed generation — called inside the ThreadPoolExecutor.
    Creates its own repo and llm inside the thread (SQLite thread-safety).
    Returns (output_path_str, HybridGenerationResult) tuple.
    """
    from generator.db.connection import get_single_connection
    from generator.metadata.introspector import OracleIntrospector

    # Create repo and llm inside the thread for SQLite thread-safety.
    repo = _build_repo(config)
    llm = LLMBridge(config)

    conn = get_single_connection(config)
    try:
        introspector = OracleIntrospector(conn)
        hybrid = HybridGenerator(
            config,
            repo,
            llm,
            introspector,
            lambda: get_single_connection(config),
            allowed_lookup_tables_resolver=_resolver_from_rule_related_tables,
        )
        result = hybrid.render_hybrid(table_name, dept_code, schema_name=schema_name)
        return str(result.output_path), result
    finally:
        conn.close()


# ── Helpers ───────────────────────────────────────────────────────────────────

def _object_name_from_path(path) -> str:
    """Extract the Oracle object name from a generated file path."""
    stem = Path(path).stem  # e.g. "PRC_EMPLOYEES_VAL_HR_HYBRID"
    return stem
