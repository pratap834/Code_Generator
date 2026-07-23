"""
generator/api/schemas.py
Pydantic v2 request/response models for the PL/SQL Code Generator REST API.

Design rules:
- Request models mirror generator/models.py dataclasses field-for-field so
  that existing examples/*.json files are valid API request bodies with zero
  translation.
- Where a Pydantic model and a dataclass are identical, a to_dataclass()
  helper does the conversion via model_validate(dataclasses.asdict(x)) to
  avoid duplicating field definitions.
- Response models are intentionally flat: APEX_JSON.PARSE handles flat JSON
  comfortably; deeply nested structures require extra PL/SQL gymnastics.
"""

from __future__ import annotations

import dataclasses
from typing import List, Optional

from pydantic import BaseModel, Field, field_validator


# ═══════════════════════════════════════════════════════════════════════════════
# Request models — mirror generator/models.py dataclasses exactly
# ═══════════════════════════════════════════════════════════════════════════════


class ColumnInfoIn(BaseModel):
    """Mirrors generator.models.ColumnInfo — one column definition."""

    column_id: int
    column_name: str
    data_type: str
    data_length: Optional[int] = None
    data_precision: Optional[int] = None
    data_scale: Optional[int] = None
    nullable: bool = True
    is_pk: bool = False
    is_fk: bool = False
    has_default: bool = False
    char_used: Optional[str] = None  # 'C' = CHAR semantics, 'B' = BYTE

    model_config = {"extra": "ignore"}


class TableMetadataIn(BaseModel):
    """Mirrors generator.models.TableMetadata."""

    schema_name: str
    table_name: str
    pk_column: str
    pk_type: str
    columns: List[ColumnInfoIn] = Field(default_factory=list)

    model_config = {"extra": "ignore"}


class BusinessRuleIn(BaseModel):
    """
    Mirrors generator.models.BusinessRule — includes related_tables so
    freeform rules can declare which tables the LLM fragment may look up.
    """

    rule_id: int
    table_id: int
    dept_id: int
    table_name: str
    dept_code: str
    rule_name: str
    rule_type: str  # 'STRUCTURED' | 'FREEFORM'
    rule_description: str
    rule_condition: Optional[str] = None
    error_message: str
    priority: int = 100
    rule_status: str = "ACTIVE"
    validated_fragment: Optional[str] = None
    is_active: bool = True
    related_tables: Optional[str] = None  # comma-separated, e.g. "JOBS,DEPARTMENTS"

    model_config = {"extra": "ignore"}

    @field_validator("rule_type")
    @classmethod
    def validate_rule_type(cls, v: str) -> str:
        if v not in ("STRUCTURED", "FREEFORM"):
            raise ValueError(f"rule_type must be 'STRUCTURED' or 'FREEFORM', got {v!r}")
        return v

    @field_validator("rule_status")
    @classmethod
    def validate_rule_status(cls, v: str) -> str:
        allowed = ("ACTIVE", "NEEDS_MANUAL_REVIEW", "DISABLED")
        if v not in allowed:
            raise ValueError(f"rule_status must be one of {allowed}, got {v!r}")
        return v


# ═══════════════════════════════════════════════════════════════════════════════
# Top-level request models
# ═══════════════════════════════════════════════════════════════════════════════


class OfflineGenerateRequest(BaseModel):
    """
    Request body for POST /api/v1/generate/offline.

    Intentionally identical in shape to the existing examples/*.json files so
    users can pass those files as request bodies with zero modification:
        curl -d @examples/offline_employees.json POST .../generate/offline
    """

    table_metadata: TableMetadataIn
    structured_rules: List[BusinessRuleIn] = Field(default_factory=list)
    freeform_rules: List[BusinessRuleIn] = Field(default_factory=list)

    model_config = {"extra": "ignore"}


class HybridGenerateRequest(BaseModel):
    """Request body for POST /api/v1/generate/hybrid (DB-backed path)."""

    table_name: str
    dept_code: str
    schema_name: Optional[str] = None

    model_config = {"extra": "ignore"}


# ═══════════════════════════════════════════════════════════════════════════════
# Response models
# ═══════════════════════════════════════════════════════════════════════════════


class GenerationResponse(BaseModel):
    """
    Successful generation response.  Flat structure so APEX_JSON.PARSE can
    access every field with a simple apex_json.get_varchar2('field_name').

    generated_sql is intentionally kept here as a fallback for small outputs
    and for direct curl/Swagger testing.  For production APEX use (especially
    wide tables with many rules), use the log_id to call
    GET /api/v1/logs/{log_id}/download instead, which streams the file
    directly and bypasses any page-item size limits.
    """

    request_id: str = Field(description="UUID4 generated at the start of this request")
    status: str = Field(description="SUCCESS | PARTIAL | FAILED")
    generated_sql: str = Field(description="Full content of the generated .sql file")
    object_name: str = Field(description="Oracle object name for the primary artifact")
    generation_method: str = Field(description="TEMPLATE | HYBRID")
    rules_applied: List[int] = Field(default_factory=list)
    failed_rules: List[int] = Field(default_factory=list)
    log_id: int = Field(description="ID in generated_code_log — use for /logs/{log_id}/download")
    generation_time_ms: int = Field(description="Wall-clock time for generation (ms)")


class LogEntryResponse(BaseModel):
    """One row from generated_code_log — returned by GET /api/v1/logs."""

    log_id: int
    table_name: str
    schema_name: str
    dept_code: str
    generation_method: str
    generated_file: str
    generation_status: str
    rules_applied: str
    error_detail: Optional[str] = None
    generated_at: str  # ISO-format string, not datetime — simpler for APEX JSON parsing


class ErrorResponse(BaseModel):
    """
    Returned for all non-200 responses.  Always includes request_id so a
    failure in APEX's error handler can be correlated back to the API access
    log even when generation never reached the point of creating a log row.
    """

    request_id: str
    error: str = Field(description="Short machine-readable error class")
    detail: str = Field(description="Human-readable error detail — safe to display, no stack trace")


# ═══════════════════════════════════════════════════════════════════════════════
# Conversion helpers — Pydantic → dataclass
# ═══════════════════════════════════════════════════════════════════════════════


def offline_request_to_project(req: OfflineGenerateRequest):
    """
    Convert an OfflineGenerateRequest into an OfflineProjectInput dataclass.

    Uses model_dump() → dataclass constructor rather than duplicating field
    assignments: if models.py gains a new field, only the Pydantic model
    above needs updating to mirror it, not this converter.
    """
    from generator.models import BusinessRule, ColumnInfo, TableMetadata
    from generator.offline_input import OfflineProjectInput

    def _to_column(col: ColumnInfoIn) -> ColumnInfo:
        return ColumnInfo(**col.model_dump())

    def _to_rule(rule: BusinessRuleIn) -> BusinessRule:
        return BusinessRule(**rule.model_dump())

    table_meta = TableMetadata(
        schema_name=req.table_metadata.schema_name,
        table_name=req.table_metadata.table_name,
        pk_column=req.table_metadata.pk_column,
        pk_type=req.table_metadata.pk_type,
        columns=[_to_column(c) for c in req.table_metadata.columns],
    )

    return OfflineProjectInput(
        table_metadata=table_meta,
        structured_rules=[_to_rule(r) for r in req.structured_rules],
        freeform_rules=[_to_rule(r) for r in req.freeform_rules],
    )
