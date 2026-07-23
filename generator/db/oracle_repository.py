"""
generator/db/oracle_repository.py
Oracle implementation of BaseRepository for the control store.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import List, Optional

import oracledb

from generator.db.base_repository import BaseRepository
from generator.models import BusinessRule, DeptMaster, GeneratedCodeLog, TableRegistration


class OracleRepository(BaseRepository):
    def __init__(self, connection: oracledb.Connection) -> None:
        self._conn = connection

    def create_schema(self) -> None:
        raise NotImplementedError(
            "Deploy sql/control_tables_ddl.sql to create the Oracle control schema."
        )

    def seed_defaults(self) -> None:
        self._execute(
            """
            BEGIN
                INSERT INTO dept_master (dept_code, dept_name, description)
                SELECT 'HR', 'Human Resources', 'HR department - employee and org data'
                FROM dual WHERE NOT EXISTS (SELECT 1 FROM dept_master WHERE dept_code = 'HR');

                INSERT INTO dept_master (dept_code, dept_name, description)
                SELECT 'FINANCE', 'Finance', 'Finance department - payroll and budget data'
                FROM dual WHERE NOT EXISTS (SELECT 1 FROM dept_master WHERE dept_code = 'FINANCE');

                INSERT INTO dept_master (dept_code, dept_name, description)
                SELECT 'SALES', 'Sales', 'Sales department - customer and revenue data'
                FROM dual WHERE NOT EXISTS (SELECT 1 FROM dept_master WHERE dept_code = 'SALES');

                COMMIT;
            END;
            """
        )

    def get_dept(self, dept_code: str) -> Optional[DeptMaster]:
        row = self._fetchone(
            "SELECT * FROM dept_master WHERE dept_code = :code AND is_active = 1",
            {"code": dept_code},
        )
        return _row_to_dept(row) if row else None

    def list_depts(self) -> List[DeptMaster]:
        rows = self._fetchall(
            "SELECT * FROM dept_master WHERE is_active = 1 ORDER BY dept_code",
            {},
        )
        return [_row_to_dept(row) for row in rows]

    def register_table(
        self,
        dept_code: str,
        schema_name: str,
        table_name: str,
        display_name: Optional[str] = None,
        pk_column: Optional[str] = None,
        pk_data_type: Optional[str] = None,
    ) -> TableRegistration:
        dept = self.get_dept(dept_code)
        if dept is None:
            raise ValueError(f"Department {dept_code!r} not found.")

        existing = self.get_table_registration(table_name, dept_code)
        if existing is None:
            self._execute(
                """
                INSERT INTO table_metadata
                    (dept_id, schema_name, table_name, display_name, pk_column, pk_data_type)
                VALUES (:dept_id, :schema_name, :table_name, :display_name, :pk_column, :pk_data_type)
                """,
                {
                    "dept_id": dept.dept_id,
                    "schema_name": schema_name.upper(),
                    "table_name": table_name.upper(),
                    "display_name": display_name,
                    "pk_column": pk_column,
                    "pk_data_type": pk_data_type,
                },
            )
        return self.get_table_registration(table_name, dept_code)  # type: ignore[return-value]

    def get_table_registration(self, table_name: str, dept_code: str) -> Optional[TableRegistration]:
        row = self._fetchone(
            """
            SELECT tm.*, dm.dept_code
            FROM table_metadata tm
            JOIN dept_master dm ON dm.dept_id = tm.dept_id
            WHERE tm.table_name = :table_name
              AND dm.dept_code = :dept_code
              AND tm.is_active = 1
              AND dm.is_active = 1
            """,
            {"table_name": table_name.upper(), "dept_code": dept_code},
        )
        return _row_to_table_reg(row) if row else None

    def list_tables(self, dept_code: str) -> List[TableRegistration]:
        rows = self._fetchall(
            """
            SELECT tm.*, dm.dept_code
            FROM table_metadata tm
            JOIN dept_master dm ON dm.dept_id = tm.dept_id
            WHERE dm.dept_code = :dept_code
              AND tm.is_active = 1
              AND dm.is_active = 1
            ORDER BY tm.table_name
            """,
            {"dept_code": dept_code},
        )
        return [_row_to_table_reg(row) for row in rows]

    def add_rule(
        self,
        table_name: str,
        dept_code: str,
        rule_name: str,
        rule_type: str,
        rule_description: str,
        error_message: str,
        rule_condition: Optional[str] = None,
        priority: int = 100,
    ) -> BusinessRule:
        reg = self.get_table_registration(table_name, dept_code)
        if reg is None:
            raise ValueError(f"Table {table_name!r} is not registered for department {dept_code!r}.")

        self._execute(
            """
            INSERT INTO business_rules
                (table_id, dept_id, rule_name, rule_type, rule_description,
                 rule_condition, error_message, priority)
            VALUES (:table_id, :dept_id, :rule_name, :rule_type, :rule_description,
                    :rule_condition, :error_message, :priority)
            """,
            {
                "table_id": reg.table_id,
                "dept_id": reg.dept_id,
                "rule_name": rule_name,
                "rule_type": rule_type,
                "rule_description": rule_description,
                "rule_condition": rule_condition,
                "error_message": error_message,
                "priority": priority,
            },
        )

        rules = self.get_rules(table_name, dept_code)
        return rules[-1]

    def get_rules(
        self,
        table_name: str,
        dept_code: str,
        rule_type: Optional[str] = None,
        active_only: bool = True,
    ) -> List[BusinessRule]:
        sql = """
            SELECT br.*, tm.table_name, tm.schema_name, dm.dept_code
            FROM business_rules br
            JOIN table_metadata tm ON tm.table_id = br.table_id
            JOIN dept_master dm ON dm.dept_id = br.dept_id
            WHERE tm.table_name = :table_name
              AND dm.dept_code = :dept_code
        """
        params = {"table_name": table_name.upper(), "dept_code": dept_code}
        if rule_type:
            sql += " AND br.rule_type = :rule_type"
            params["rule_type"] = rule_type
        if active_only:
            sql += " AND br.is_active = 1 AND br.rule_status = 'ACTIVE'"
        sql += " ORDER BY br.priority, br.rule_id"
        rows = self._fetchall(sql, params)
        return [_row_to_rule(row) for row in rows]

    def mark_needs_review(self, rule_id: int, error_detail: str) -> None:
        self._execute(
            """
            UPDATE business_rules
            SET rule_status = 'NEEDS_MANUAL_REVIEW', modified_at = :modified_at
            WHERE rule_id = :rule_id
            """,
            {"modified_at": datetime.now(timezone.utc), "rule_id": rule_id},
        )

    def save_validated_fragment(self, rule_id: int, fragment: str) -> None:
        self._execute(
            """
            UPDATE business_rules
            SET validated_fragment = :fragment, modified_at = :modified_at
            WHERE rule_id = :rule_id
            """,
            {"modified_at": datetime.now(timezone.utc), "rule_id": rule_id, "fragment": fragment},
        )

    def log_generation(self, entry: GeneratedCodeLog) -> int:
        self._execute(
            """
            INSERT INTO generated_code_log
                (table_name, schema_name, dept_code, generation_method,
                 generated_file, generation_status, rules_applied, error_detail)
            VALUES (:table_name, :schema_name, :dept_code, :generation_method,
                    :generated_file, :generation_status, :rules_applied, :error_detail)
            """,
            {
                "table_name": entry.table_name,
                "schema_name": entry.schema_name,
                "dept_code": entry.dept_code,
                "generation_method": entry.generation_method,
                "generated_file": entry.generated_file,
                "generation_status": entry.generation_status,
                "rules_applied": entry.rules_applied,
                "error_detail": entry.error_detail,
            },
        )
        row = self._fetchone("SELECT MAX(log_id) AS log_id FROM generated_code_log", {})
        return int(row["LOG_ID"]) if row and row["LOG_ID"] is not None else 0

    def get_recent_logs(self, limit: int = 20) -> List[GeneratedCodeLog]:
        rows = self._fetchall(
            "SELECT * FROM generated_code_log ORDER BY log_id DESC FETCH FIRST :limit ROWS ONLY",
            {"limit": limit},
        )
        return [_row_to_log(row) for row in rows]

    def _fetchone(self, sql: str, params: dict) -> Optional[oracledb.Row]:
        with self._conn.cursor() as cur:
            cur.execute(sql, params)
            return cur.fetchone()

    def _fetchall(self, sql: str, params: dict) -> list[oracledb.Row]:
        with self._conn.cursor() as cur:
            cur.execute(sql, params)
            return cur.fetchall()

    def _execute(self, sql: str, params: dict) -> None:
        with self._conn.cursor() as cur:
            cur.execute(sql, params)
        self._conn.commit()


def _row_to_dept(row: oracledb.Row) -> DeptMaster:
    return DeptMaster(
        dept_id=row["DEPT_ID"],
        dept_code=row["DEPT_CODE"],
        dept_name=row["DEPT_NAME"],
        description=row["DESCRIPTION"],
        is_active=bool(row["IS_ACTIVE"]),
    )


def _row_to_table_reg(row: oracledb.Row) -> TableRegistration:
    return TableRegistration(
        table_id=row["TABLE_ID"],
        dept_id=row["DEPT_ID"],
        dept_code=row["DEPT_CODE"],
        schema_name=row["SCHEMA_NAME"],
        table_name=row["TABLE_NAME"],
        display_name=row["DISPLAY_NAME"],
        pk_column=row["PK_COLUMN"],
        pk_data_type=row["PK_DATA_TYPE"],
        is_active=bool(row["IS_ACTIVE"]),
    )


def _row_to_rule(row: oracledb.Row) -> BusinessRule:
    return BusinessRule(
        rule_id=row["RULE_ID"],
        table_id=row["TABLE_ID"],
        dept_id=row["DEPT_ID"],
        table_name=row["TABLE_NAME"],
        dept_code=row["DEPT_CODE"],
        rule_name=row["RULE_NAME"],
        rule_type=row["RULE_TYPE"],
        rule_description=row["RULE_DESCRIPTION"],
        rule_condition=row["RULE_CONDITION"],
        error_message=row["ERROR_MESSAGE"],
        priority=row["PRIORITY"],
        rule_status=row["RULE_STATUS"],
        validated_fragment=row["VALIDATED_FRAGMENT"],
        is_active=bool(row["IS_ACTIVE"]),
    )


def _row_to_log(row: oracledb.Row) -> GeneratedCodeLog:
    return GeneratedCodeLog(
        log_id=row["LOG_ID"],
        table_name=row["TABLE_NAME"],
        schema_name=row["SCHEMA_NAME"],
        dept_code=row["DEPT_CODE"],
        generation_method=row["GENERATION_METHOD"],
        generated_file=row["GENERATED_FILE"],
        generation_status=row["GENERATION_STATUS"],
        rules_applied=row["RULES_APPLIED"] or "",
        error_detail=row["ERROR_DETAIL"],
        generated_at=row["GENERATED_AT"],
    )