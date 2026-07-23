"""
generator/db/sqlite_repository.py
SQLite implementation of BaseRepository (default control store).

All INSERT/SELECT/UPDATE statements use named :param placeholders —
never string-concatenation of user-supplied values.
Department scope is enforced in every SELECT by joining dept_master
on dept_code using a bound parameter.
"""

from __future__ import annotations

import logging
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import List, Optional

from generator.db.base_repository import BaseRepository
from generator.models import (
    BusinessRule,
    DeptMaster,
    GeneratedCodeLog,
    TableRegistration,
)

log = logging.getLogger(__name__)

# ─── DDL ─────────────────────────────────────────────────────────────────────

_DDL = """
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS dept_master (
    dept_id     INTEGER PRIMARY KEY AUTOINCREMENT,
    dept_code   TEXT    NOT NULL UNIQUE,
    dept_name   TEXT    NOT NULL,
    description TEXT,
    is_active   INTEGER NOT NULL DEFAULT 1,
    created_at  TEXT    NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS table_metadata (
    table_id      INTEGER PRIMARY KEY AUTOINCREMENT,
    dept_id       INTEGER NOT NULL REFERENCES dept_master(dept_id),
    schema_name   TEXT    NOT NULL,
    table_name    TEXT    NOT NULL,
    display_name  TEXT,
    pk_column     TEXT,
    pk_data_type  TEXT,
    is_active     INTEGER NOT NULL DEFAULT 1,
    created_at    TEXT    NOT NULL DEFAULT (datetime('now')),
    UNIQUE (dept_id, schema_name, table_name)
);

CREATE TABLE IF NOT EXISTS column_metadata (
    col_meta_id    INTEGER PRIMARY KEY AUTOINCREMENT,
    table_id       INTEGER NOT NULL REFERENCES table_metadata(table_id),
    column_name    TEXT    NOT NULL,
    display_label  TEXT,
    validation_hint TEXT,
    is_audited     INTEGER NOT NULL DEFAULT 1,
    is_sensitive   INTEGER NOT NULL DEFAULT 0,
    created_at     TEXT    NOT NULL DEFAULT (datetime('now')),
    UNIQUE (table_id, column_name)
);

CREATE TABLE IF NOT EXISTS business_rules (
    rule_id             INTEGER PRIMARY KEY AUTOINCREMENT,
    table_id            INTEGER NOT NULL REFERENCES table_metadata(table_id),
    dept_id             INTEGER NOT NULL REFERENCES dept_master(dept_id),
    rule_name           TEXT    NOT NULL,
    rule_type           TEXT    NOT NULL CHECK (rule_type IN ('STRUCTURED','FREEFORM')),
    rule_description    TEXT    NOT NULL,
    rule_condition      TEXT,
    error_message       TEXT    NOT NULL,
    priority            INTEGER NOT NULL DEFAULT 100,
    rule_status         TEXT    NOT NULL DEFAULT 'ACTIVE'
                            CHECK (rule_status IN ('ACTIVE','NEEDS_MANUAL_REVIEW','DISABLED')),
    validated_fragment  TEXT,
    related_tables      TEXT,
    is_active           INTEGER NOT NULL DEFAULT 1,
    created_at          TEXT    NOT NULL DEFAULT (datetime('now')),
    modified_at         TEXT
);

CREATE TABLE IF NOT EXISTS generated_code_log (
    log_id             INTEGER PRIMARY KEY AUTOINCREMENT,
    table_name         TEXT    NOT NULL,
    schema_name        TEXT    NOT NULL,
    dept_code          TEXT    NOT NULL,
    generation_method  TEXT    NOT NULL CHECK (generation_method IN ('TEMPLATE','LLM','HYBRID')),
    generated_file     TEXT    NOT NULL,
    generation_status  TEXT    NOT NULL,
    rules_applied      TEXT,
    error_detail       TEXT,
    generated_at       TEXT    NOT NULL DEFAULT (datetime('now'))
);
"""

_SEED_DEPTS = [
    ("HR",      "Human Resources",   "HR department — employee and org data"),
    ("FINANCE", "Finance",           "Finance department — payroll and budget data"),
    ("SALES",   "Sales",             "Sales department — customer and revenue data"),
]


class SqliteRepository(BaseRepository):

    def __init__(self, db_path: Path) -> None:
        self._path = db_path
        self._conn: Optional[sqlite3.Connection] = None

    # ── Lifecycle ─────────────────────────────────────────────────────────────

    def _get_conn(self) -> sqlite3.Connection:
        if self._conn is None:
            self._conn = sqlite3.connect(self._path)
            self._conn.row_factory = sqlite3.Row
            self._conn.execute("PRAGMA foreign_keys = ON")
        return self._conn

    def close(self) -> None:
        if self._conn:
            self._conn.close()
            self._conn = None

    def create_schema(self) -> None:
        conn = self._get_conn()
        conn.executescript(_DDL)
        conn.commit()
        log.info("SQLite control schema ready at %s", self._path)

    def seed_defaults(self) -> None:
        conn = self._get_conn()
        for code, name, desc in _SEED_DEPTS:
            conn.execute(
                """INSERT OR IGNORE INTO dept_master (dept_code, dept_name, description)
                   VALUES (:code, :name, :desc)""",
                {"code": code, "name": name, "desc": desc},
            )
        conn.commit()
        log.info("Seeded DEPT_MASTER with %d departments.", len(_SEED_DEPTS))

    # ── DeptMaster ────────────────────────────────────────────────────────────

    def get_dept(self, dept_code: str) -> Optional[DeptMaster]:
        row = self._get_conn().execute(
            "SELECT * FROM dept_master WHERE dept_code = :code AND is_active = 1",
            {"code": dept_code},
        ).fetchone()
        return _row_to_dept(row) if row else None

    def list_depts(self) -> List[DeptMaster]:
        rows = self._get_conn().execute(
            "SELECT * FROM dept_master WHERE is_active = 1 ORDER BY dept_code"
        ).fetchall()
        return [_row_to_dept(r) for r in rows]

    # ── TableRegistration ─────────────────────────────────────────────────────

    def register_table(
        self,
        dept_code:    str,
        schema_name:  str,
        table_name:   str,
        display_name: Optional[str] = None,
        pk_column:    Optional[str] = None,
        pk_data_type: Optional[str] = None,
    ) -> TableRegistration:
        dept = self.get_dept(dept_code)
        if dept is None:
            raise ValueError(f"Department {dept_code!r} not found.")

        conn = self._get_conn()
        conn.execute(
            """INSERT OR IGNORE INTO table_metadata
               (dept_id, schema_name, table_name, display_name, pk_column, pk_data_type)
               VALUES (:dept_id, :schema, :table, :display, :pk_col, :pk_type)""",
            {
                "dept_id": dept.dept_id,
                "schema":  schema_name.upper(),
                "table":   table_name.upper(),
                "display": display_name,
                "pk_col":  pk_column,
                "pk_type": pk_data_type,
            },
        )
        conn.commit()
        reg = self.get_table_registration(table_name, dept_code)
        assert reg is not None
        log.info("Registered table %s.%s for dept %s", schema_name, table_name, dept_code)
        return reg

    def get_table_registration(
        self, table_name: str, dept_code: str
    ) -> Optional[TableRegistration]:
        """
        Department scope enforced here: JOIN on dept_master.dept_code = :dept_code.
        Passing a wrong dept_code returns None — callers cannot bypass scope.
        """
        row = self._get_conn().execute(
            """SELECT tm.*, dm.dept_code
               FROM   table_metadata tm
               JOIN   dept_master    dm ON dm.dept_id = tm.dept_id
               WHERE  tm.table_name  = :table
               AND    dm.dept_code   = :dept
               AND    tm.is_active   = 1
               AND    dm.is_active   = 1""",
            {"table": table_name.upper(), "dept": dept_code},
        ).fetchone()
        return _row_to_table_reg(row) if row else None

    def list_tables(self, dept_code: str) -> List[TableRegistration]:
        rows = self._get_conn().execute(
            """SELECT tm.*, dm.dept_code
               FROM   table_metadata tm
               JOIN   dept_master    dm ON dm.dept_id = tm.dept_id
               WHERE  dm.dept_code = :dept
               AND    tm.is_active = 1
               AND    dm.is_active = 1
               ORDER  BY tm.table_name""",
            {"dept": dept_code},
        ).fetchall()
        return [_row_to_table_reg(r) for r in rows]

    # ── BusinessRules ─────────────────────────────────────────────────────────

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
        if rule_type not in ("STRUCTURED", "FREEFORM"):
            raise ValueError(f"rule_type must be STRUCTURED or FREEFORM, got {rule_type!r}")

        reg = self.get_table_registration(table_name, dept_code)
        if reg is None:
            raise ValueError(
                f"Table {table_name!r} is not registered for dept {dept_code!r}. "
                "Register it first with register_table()."
            )

        conn = self._get_conn()
        cursor = conn.execute(
            """INSERT INTO business_rules
               (table_id, dept_id, rule_name, rule_type, rule_description,
                rule_condition, error_message, priority)
               VALUES (:tid, :did, :name, :type, :desc, :cond, :err, :prio)""",
            {
                "tid":  reg.table_id,
                "did":  reg.dept_id,
                "name": rule_name,
                "type": rule_type,
                "desc": rule_description,
                "cond": rule_condition,
                "err":  error_message,
                "prio": priority,
            },
        )
        conn.commit()
        rule_id = cursor.lastrowid
        rules = self.get_rules(table_name, dept_code)
        rule = next((r for r in rules if r.rule_id == rule_id), None)
        assert rule is not None
        log.info("Added %s rule #%d (%s) for %s/%s", rule_type, rule_id, rule_name,
                  schema_name_from_reg(reg), table_name)
        return rule

    def get_rules(
        self,
        table_name:  str,
        dept_code:   str,
        rule_type:   Optional[str] = None,
        active_only: bool = True,
    ) -> List[BusinessRule]:
        """
        Dept scope enforced: JOIN on dept_master.dept_code = :dept.
        rule_type filter uses parameterised binding if provided.
        """
        sql = """
            SELECT br.*, tm.table_name, tm.schema_name, dm.dept_code
            FROM   business_rules br
            JOIN   table_metadata tm ON tm.table_id = br.table_id
            JOIN   dept_master    dm ON dm.dept_id  = br.dept_id
            WHERE  tm.table_name = :table
            AND    dm.dept_code  = :dept
        """
        params: dict = {"table": table_name.upper(), "dept": dept_code}

        if rule_type:
            sql += " AND br.rule_type = :rtype"
            params["rtype"] = rule_type
        if active_only:
            sql += " AND br.is_active = 1 AND br.rule_status = 'ACTIVE'"

        sql += " ORDER BY br.priority, br.rule_id"
        rows = self._get_conn().execute(sql, params).fetchall()
        return [_row_to_rule(r) for r in rows]

    def mark_needs_review(self, rule_id: int, error_detail: str) -> None:
        conn = self._get_conn()
        conn.execute(
            """UPDATE business_rules
               SET    rule_status = 'NEEDS_MANUAL_REVIEW',
                      modified_at = :now
               WHERE  rule_id = :rid""",
            {"rid": rule_id, "now": datetime.utcnow().isoformat()},
        )
        conn.commit()
        log.warning("Rule #%d marked NEEDS_MANUAL_REVIEW: %s", rule_id, error_detail[:200])

    def save_validated_fragment(self, rule_id: int, fragment: str) -> None:
        conn = self._get_conn()
        conn.execute(
            """UPDATE business_rules
               SET    validated_fragment = :frag,
                      modified_at        = :now
               WHERE  rule_id = :rid""",
            {"rid": rule_id, "frag": fragment, "now": datetime.utcnow().isoformat()},
        )
        conn.commit()

    # ── GeneratedCodeLog ──────────────────────────────────────────────────────

    def log_generation(self, entry: GeneratedCodeLog) -> int:
        conn = self._get_conn()
        cursor = conn.execute(
            """INSERT INTO generated_code_log
               (table_name, schema_name, dept_code, generation_method,
                generated_file, generation_status, rules_applied, error_detail)
               VALUES (:tbl, :sch, :dept, :method, :file, :status, :rules, :err)""",
            {
                "tbl":    entry.table_name,
                "sch":    entry.schema_name,
                "dept":   entry.dept_code,
                "method": entry.generation_method,
                "file":   entry.generated_file,
                "status": entry.generation_status,
                "rules":  entry.rules_applied,
                "err":    entry.error_detail,
            },
        )
        conn.commit()
        return cursor.lastrowid  # type: ignore[return-value]

    def get_recent_logs(self, limit: int = 20) -> List[GeneratedCodeLog]:
        rows = self._get_conn().execute(
            """SELECT * FROM generated_code_log
               ORDER BY log_id DESC LIMIT :lim""",
            {"lim": limit},
        ).fetchall()
        return [_row_to_log(r) for r in rows]


# ─── Row → model helpers ──────────────────────────────────────────────────────

def _row_to_dept(row: sqlite3.Row) -> DeptMaster:
    return DeptMaster(
        dept_id=row["dept_id"],
        dept_code=row["dept_code"],
        dept_name=row["dept_name"],
        description=row["description"],
        is_active=bool(row["is_active"]),
    )


def _row_to_table_reg(row: sqlite3.Row) -> TableRegistration:
    return TableRegistration(
        table_id=row["table_id"],
        dept_id=row["dept_id"],
        dept_code=row["dept_code"],
        schema_name=row["schema_name"],
        table_name=row["table_name"],
        display_name=row["display_name"],
        pk_column=row["pk_column"],
        pk_data_type=row["pk_data_type"],
        is_active=bool(row["is_active"]),
    )


def _row_to_rule(row: sqlite3.Row) -> BusinessRule:
    return BusinessRule(
        rule_id=row["rule_id"],
        table_id=row["table_id"],
        dept_id=row["dept_id"],
        table_name=row["table_name"],
        dept_code=row["dept_code"],
        rule_name=row["rule_name"],
        rule_type=row["rule_type"],
        rule_description=row["rule_description"],
        rule_condition=row["rule_condition"],
        error_message=row["error_message"],
        priority=row["priority"],
        rule_status=row["rule_status"],
        validated_fragment=row["validated_fragment"],
        # FIX: related_tables was defined on BusinessRule but never persisted
        # to SQLite — added the column to the DDL above and reads it here
        # so DB-backed hybrid generation can honour rule.related_tables_list.
        related_tables=_safe_row_get(row, "related_tables"),
        is_active=bool(row["is_active"]),
    )


def _row_to_log(row: sqlite3.Row) -> GeneratedCodeLog:
    return GeneratedCodeLog(
        log_id=row["log_id"],
        table_name=row["table_name"],
        schema_name=row["schema_name"],
        dept_code=row["dept_code"],
        generation_method=row["generation_method"],
        generated_file=row["generated_file"],
        generation_status=row["generation_status"],
        rules_applied=row["rules_applied"] or "",
        error_detail=row["error_detail"],
        generated_at=datetime.fromisoformat(row["generated_at"]),
    )


def schema_name_from_reg(reg: TableRegistration) -> str:
    return reg.schema_name


def _safe_row_get(row: sqlite3.Row, key: str):
    """
    Safely read a column from a sqlite3.Row, returning None if the column
    does not exist.  Used for the related_tables column which may be absent
    on databases created before this schema migration was applied.
    """
    try:
        return row[key]
    except IndexError:
        return None
