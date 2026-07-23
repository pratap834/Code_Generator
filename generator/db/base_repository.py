"""
generator/db/base_repository.py
Abstract base class for the control-store repository.

Implemented by:
  - SqliteRepository  (default, no Oracle needed for control store)
  - OracleRepository  (when CONTROL_DB_TYPE=oracle)

This interface is the ONLY way the rest of the tool touches control-store data.
Swapping backends is a config change (CONTROL_DB_TYPE), not a code change.

All methods that accept user-supplied values (dept_code, rule text, table names
passed in by the user at the CLI) use parameterised queries internally.
Schema/table names from Oracle's own data dictionary are trusted and may be
interpolated into DDL strings only after whitelist-validation against ALL_OBJECTS.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import List, Optional

from generator.models import (
    BusinessRule,
    DeptMaster,
    GeneratedCodeLog,
    TableRegistration,
)


class BaseRepository(ABC):

    # ── Schema / setup ────────────────────────────────────────────────────────

    @abstractmethod
    def create_schema(self) -> None:
        """Create all control tables if they don't already exist."""

    @abstractmethod
    def seed_defaults(self) -> None:
        """Seed DEPT_MASTER with HR, FINANCE, SALES and any bootstrap data."""

    # ── DeptMaster ────────────────────────────────────────────────────────────

    @abstractmethod
    def get_dept(self, dept_code: str) -> Optional[DeptMaster]:
        """Fetch an active department by code (bind-variable safe)."""

    @abstractmethod
    def list_depts(self) -> List[DeptMaster]:
        """List all active departments."""

    # ── TableRegistration ─────────────────────────────────────────────────────

    @abstractmethod
    def register_table(
        self,
        dept_code:   str,
        schema_name: str,
        table_name:  str,
        display_name: Optional[str] = None,
        pk_column:   Optional[str]  = None,
        pk_data_type: Optional[str] = None,
    ) -> TableRegistration:
        """Register a table in the control store for a given department."""

    @abstractmethod
    def get_table_registration(
        self, table_name: str, dept_code: str
    ) -> Optional[TableRegistration]:
        """
        Fetch a table registration. Returns None if the table is not registered
        for this department (enforces department scope — callers cannot bypass
        by passing a different dept_code).
        """

    @abstractmethod
    def list_tables(self, dept_code: str) -> List[TableRegistration]:
        """List tables registered for a given department."""

    # ── BusinessRules ─────────────────────────────────────────────────────────

    @abstractmethod
    def add_rule(
        self,
        table_name:       str,
        dept_code:        str,
        rule_name:        str,
        rule_type:        str,
        rule_description: str,
        error_message:    str,
        rule_condition:   Optional[str] = None,
        priority:         int = 100,
    ) -> BusinessRule:
        """Insert a new business rule. rule_type must be STRUCTURED or FREEFORM."""

    @abstractmethod
    def get_rules(
        self,
        table_name: str,
        dept_code:  str,
        rule_type:  Optional[str] = None,
        active_only: bool = True,
    ) -> List[BusinessRule]:
        """
        Fetch rules for a table/department.
        Dept scope is enforced in the WHERE clause: callers cannot retrieve
        rules for tables outside their department.
        """

    @abstractmethod
    def mark_needs_review(self, rule_id: int, error_detail: str) -> None:
        """
        Hard stop: set rule_status = 'NEEDS_MANUAL_REVIEW'.
        Rule will be excluded from generation until manually fixed.
        """

    @abstractmethod
    def save_validated_fragment(self, rule_id: int, fragment: str) -> None:
        """Persist a validated LLM fragment against the rule."""

    # ── GeneratedCodeLog ──────────────────────────────────────────────────────

    @abstractmethod
    def log_generation(self, entry: GeneratedCodeLog) -> int:
        """Insert a generation log entry, return generated log_id."""

    @abstractmethod
    def get_recent_logs(self, limit: int = 20) -> List[GeneratedCodeLog]:
        """Return the most recent generation log entries."""
