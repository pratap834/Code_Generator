"""
generator/models.py
Shared typed data models for the PL/SQL Code Generator.
Uses Python dataclasses (stdlib, no extra deps) for metadata structures
and plain dataclasses for control-store entities.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import List, Optional


# ═══════════════════════════════════════════════════════════════════════════════
# Oracle data-dictionary models  (read-only, never written by the tool)
# ═══════════════════════════════════════════════════════════════════════════════

@dataclass
class ColumnInfo:
    """Represents one column from ALL_TAB_COLUMNS, ordered by column_id."""
    column_id:      int
    column_name:    str          # always UPPER from Oracle dict
    data_type:      str
    data_length:    Optional[int]
    data_precision: Optional[int]
    data_scale:     Optional[int]
    nullable:       bool         # True = nullable
    is_pk:          bool
    is_fk:          bool
    has_default:    bool
    char_used:      Optional[str]  # 'C' = CHAR semantics, 'B' = BYTE

    @property
    def plsql_type(self) -> str:
        """Canonical PL/SQL type string (safe to embed in templates)."""
        t = self.data_type
        if t in ("VARCHAR2", "CHAR", "NVARCHAR2"):
            sem = " CHAR" if self.char_used == "C" else " BYTE"
            return f"{t}({self.data_length}{sem})"
        if t == "NUMBER":
            if self.data_precision is not None:
                scale = f",{self.data_scale}" if self.data_scale is not None else ""
                return f"NUMBER({self.data_precision}{scale})"
            return "NUMBER"
        if t == "FLOAT":
            if self.data_precision is not None:
                return f"FLOAT({self.data_precision})"
            return "FLOAT"
        # DATE, TIMESTAMP*, CLOB, BLOB, BFILE, BINARY_FLOAT, BINARY_DOUBLE …
        return t

    @property
    def param_name(self) -> str:
        """Lower-case parameter name (p_column_name)."""
        return f"p_{self.column_name.lower()}"

    @property
    def quoted_name(self) -> str:
        """
        Returns the column name, quoted only if it is not a simple identifier
        (mixed-case, reserved word, or contains non-alphanumeric chars).
        """
        if self.column_name == self.column_name.upper() and \
                self.column_name.replace("_", "").isalnum():
            return self.column_name
        return f'"{self.column_name}"'


@dataclass
class TableMetadata:
    """Full introspected metadata for one table."""
    schema_name: str           # e.g. 'HR'
    table_name:  str           # e.g. 'EMPLOYEES' (always UPPER)
    pk_column:   str           # First PK column
    pk_type:     str           # PL/SQL type of PK
    columns:     List[ColumnInfo] = field(default_factory=list)

    @property
    def non_pk_columns(self) -> List[ColumnInfo]:
        return [c for c in self.columns if not c.is_pk]

    @property
    def full_name(self) -> str:
        return f"{self.schema_name}.{self.table_name}"

    @property
    def pkg_name(self) -> str:
        """Generated CRUD package name (truncated to 30 chars)."""
        raw = f"PKG_{self.table_name}_CRUD"
        return raw[:30]

    @property
    def trigger_name(self) -> str:
        """Generated audit trigger name (truncated to 30 chars)."""
        raw = f"TRG_{self.table_name}_AUD"
        return raw[:30]

    @property
    def validation_proc_name(self) -> str:
        """Generated validation procedure name (truncated to 30 chars)."""
        raw = f"PRC_{self.table_name}_VAL"
        return raw[:30]


# ═══════════════════════════════════════════════════════════════════════════════
# Control-store entity models  (read/written by the tool)
# ═══════════════════════════════════════════════════════════════════════════════

@dataclass
class DeptMaster:
    dept_id:     int
    dept_code:   str   # e.g. 'HR', 'FINANCE', 'SALES'
    dept_name:   str
    description: Optional[str]
    is_active:   bool = True


@dataclass
class TableRegistration:
    """A table registered in the generator's control store."""
    table_id:      int
    dept_id:       int
    dept_code:     str
    schema_name:   str
    table_name:    str
    display_name:  Optional[str]
    pk_column:     Optional[str]
    pk_data_type:  Optional[str]
    is_active:     bool = True


@dataclass
class BusinessRule:
    rule_id:          int
    table_id:         int
    dept_id:          int
    table_name:       str
    dept_code:        str
    rule_name:        str
    rule_type:        str       # 'STRUCTURED' | 'FREEFORM'
    rule_description: str
    rule_condition:   Optional[str]   # For STRUCTURED: PL/SQL condition
    error_message:    str
    priority:         int = 100
    rule_status:      str = "ACTIVE"  # 'ACTIVE'|'NEEDS_MANUAL_REVIEW'|'DISABLED'
    validated_fragment: Optional[str] = None
    is_active:        bool = True
    # FIX: new field. For FREEFORM rules only — comma-separated list of table
    # names (e.g. "JOBS,DEPARTMENTS") the LLM fragment is permitted to SELECT
    # from. Previously this had no home in the model at all, so any rule that
    # genuinely needed a lookup on another table was silently doomed to fail
    # Phase 4's denylist check no matter what the user asked for.
    related_tables:   Optional[str] = None

    def __post_init__(self) -> None:
        if self.rule_type not in ("STRUCTURED", "FREEFORM"):
            raise ValueError(f"rule_type must be STRUCTURED or FREEFORM, got {self.rule_type!r}")

    @property
    def related_tables_list(self) -> List[str]:
        """Parsed, upper-cased, whitespace-trimmed list of related_tables."""
        if not self.related_tables:
            return []
        return [t.strip().upper() for t in self.related_tables.split(",") if t.strip()]


@dataclass
class GeneratedCodeLog:
    log_id:            Optional[int]
    table_name:        str
    schema_name:       str
    dept_code:         str
    generation_method: str       # 'TEMPLATE' | 'LLM' | 'HYBRID'
    generated_file:    str       # Path to .sql file on disk
    generation_status: str       # 'SUCCESS' | 'PARTIAL' | 'FAILED'
    rules_applied:     str       # Comma-separated rule IDs
    error_detail:      Optional[str]
    generated_at:      datetime = field(default_factory=datetime.utcnow)

    def __post_init__(self) -> None:
        if self.generation_method not in ("TEMPLATE", "LLM", "HYBRID"):
            raise ValueError(
                f"generation_method must be TEMPLATE, LLM, or HYBRID, got {self.generation_method!r}"
            )


# ═══════════════════════════════════════════════════════════════════════════════
# Validation result  (Phase 4)
# ═══════════════════════════════════════════════════════════════════════════════

@dataclass
class ValidationResult:
    is_valid:       bool
    status:         str        # 'ACCEPTED' | 'FAILED_DENYLIST' | 'FAILED_SYNTAX' | 'FAILED_RETRY'
    error_detail:   Optional[str] = None
    safe_fragment:  Optional[str] = None   # Non-None only when is_valid=True