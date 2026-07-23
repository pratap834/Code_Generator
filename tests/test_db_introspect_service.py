"""
Tests for generator.services.db_introspect_service.

No live Oracle. The service takes an injected connection + LLM client, so
we build fakes that emit deterministic rows / responses.
"""

from __future__ import annotations

from contextlib import contextmanager
from typing import Any

import pytest

from generator.services.db_introspect_service import (
    DbIntrospectService,
    PlsqlGenerationResult,
    _extract_fragment,
)


# ── Fakes ────────────────────────────────────────────────────────────────────

class FakeCursor:
    def __init__(self, script):
        self._script = script  # list of (sql_substring, rows) tuples
        self._rows: list[Any] = []

    def execute(self, sql, params=None):
        for needle, rows in self._script:
            if needle in sql:
                self._rows = list(rows)
                return
        raise AssertionError(f"Unexpected SQL: {sql!r}")

    def fetchall(self):
        return self._rows

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False


class FakeConnection:
    def __init__(self, script):
        self._script = script

    def cursor(self):
        return FakeCursor(self._script)

    def close(self):
        pass


class FakeLlm:
    def __init__(self, response: str):
        self.response = response
        self.calls: list[tuple[str, str]] = []

    def call_llm(self, prompt: str, context_label: str = "") -> str:
        self.calls.append((prompt, context_label))
        return self.response


# ── Test data ────────────────────────────────────────────────────────────────

def _hr_script():
    """Fake ALL_* query results for an HR-style schema."""
    return [
        # OracleIntrospector.list_tables uses "FROM all_objects" WHERE object_type = 'TABLE'
        ("object_type = 'TABLE'", [("EMPLOYEES",), ("DEPARTMENTS",)]),
        # _read_columns_compact
        ("all_tab_columns", [
            ("EMPLOYEE_ID", "NUMBER", 22, "N"),
            ("FIRST_NAME", "VARCHAR2", 20, "Y"),
            ("SALARY", "NUMBER", 22, "Y"),
        ]),
        # _list_procedural_objects
        ("object_type IN ('PROCEDURE', 'FUNCTION', 'PACKAGE')", [
            ("RAISE_SALARY", "PROCEDURE"),
            ("HR_UTIL", "PACKAGE"),
        ]),
    ]


# ── Tests ────────────────────────────────────────────────────────────────────

def test_extract_fragment_ok():
    raw = "chatter --FRAGMENT_START--\nBEGIN NULL; END;\n--FRAGMENT_END-- more"
    assert _extract_fragment(raw) == "BEGIN NULL; END;"


def test_extract_fragment_missing_delims():
    with pytest.raises(ValueError):
        _extract_fragment("no delimiters here")


def test_extract_fragment_cannot_generate_raises():
    raw = "--FRAGMENT_START--\n-- CANNOT_GENERATE: missing SALARY column\n--FRAGMENT_END--"
    with pytest.raises(ValueError, match="cannot generate"):
        _extract_fragment(raw)


def test_introspect_schema_reads_tables_and_procs():
    conn = FakeConnection(_hr_script())
    llm = FakeLlm(response="unused")
    svc = DbIntrospectService(conn, llm)

    summary = svc.introspect_schema("hr")

    assert summary.schema_name == "HR"
    assert set(summary.tables) == {"EMPLOYEES", "DEPARTMENTS"}
    # Same fake column set is returned for both tables in this fixture; that's fine —
    # we're testing wiring, not per-table variance.
    emp_cols = summary.tables["EMPLOYEES"]
    assert emp_cols[0]["name"] == "EMPLOYEE_ID"
    assert emp_cols[0]["nullable"] is False
    assert {p.object_name for p in summary.procedures} == {"RAISE_SALARY", "HR_UTIL"}


def test_generate_plsql_prompts_llm_and_returns_result():
    conn = FakeConnection(_hr_script())
    plsql = (
        "PROCEDURE bump_salary(p_id IN NUMBER, p_amt IN NUMBER) IS\n"
        "BEGIN\n"
        "  UPDATE EMPLOYEES SET SALARY = SALARY + p_amt WHERE EMPLOYEE_ID = p_id;\n"
        "END;"
    )
    llm = FakeLlm(response=f"--FRAGMENT_START--\n{plsql}\n--FRAGMENT_END--")
    svc = DbIntrospectService(conn, llm)

    result = svc.generate_plsql_for_need("HR", "raise an employee's salary by a given amount")

    assert isinstance(result, PlsqlGenerationResult)
    assert "UPDATE EMPLOYEES" in result.plsql
    assert "EMPLOYEES" in result.referenced_tables
    assert result.is_grounded, f"unexpected unknowns: {result.unknown_references}"

    # Prompt should include the introspected schema summary.
    (prompt, label) = llm.calls[0]
    assert "SCHEMA: HR" in prompt
    assert "TABLE EMPLOYEES" in prompt
    assert "PROCEDURE RAISE_SALARY" in prompt
    assert label.startswith("db-gen:")


def test_generate_plsql_flags_unknown_identifiers():
    conn = FakeConnection(_hr_script())
    plsql = "BEGIN UPDATE BOGUS_TABLE SET X = 1; END;"
    llm = FakeLlm(response=f"--FRAGMENT_START--\n{plsql}\n--FRAGMENT_END--")
    svc = DbIntrospectService(conn, llm)

    result = svc.generate_plsql_for_need("HR", "do something")

    assert not result.is_grounded
    assert "BOGUS_TABLE" in result.unknown_references
    # And a real table it did reference is NOT flagged as unknown.
    assert "EMPLOYEES" not in result.unknown_references
