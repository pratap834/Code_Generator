"""
generator/metadata/introspector.py
Reads Oracle data dictionary to produce TableMetadata.

Design principles:
- All queries use bind variables (:param style) for any user-supplied values.
- Table/schema names entered by the user are whitelist-validated against
  ALL_OBJECTS before being trusted — never interpolated raw into SQL.
- Column ordering is ALWAYS enforced by ORDER BY column_id (never relies on
  ALL_TAB_COLUMNS' implicit ordering, which is not guaranteed stable).
- Case-sensitive (quoted) identifiers are handled: stored as Oracle returns
  them from the dict, passed through quoted_name property in ColumnInfo.
- The introspector reads ONLY from Oracle data dictionary views (ALL_*),
  it never touches the business tables themselves.
"""

from __future__ import annotations

import logging
import re
from typing import Optional

import oracledb

from generator.models import ColumnInfo, TableMetadata

log = logging.getLogger(__name__)


class OracleIntrospector:
    """
    Connects to Oracle and reads ALL_TAB_COLUMNS, ALL_CONSTRAINTS,
    ALL_CONS_COLUMNS to build a typed TableMetadata object.

    Requires SELECT on ALL_TAB_COLUMNS, ALL_CONSTRAINTS, ALL_CONS_COLUMNS,
    ALL_OBJECTS (all granted via PUBLIC by default in Oracle).
    """

    def __init__(self, connection: oracledb.Connection) -> None:
        self._conn = connection

    # ── Public API ────────────────────────────────────────────────────────────

    def get_table_metadata(
        self,
        table_name:  str,
        schema_name: str,
    ) -> TableMetadata:
        """
        Full introspection for one table.
        Raises ValueError if the table does not exist in ALL_OBJECTS.
        """
        schema = schema_name.upper()
        table  = table_name.upper()

        # Step 1 — validate the table actually exists (whitelist check)
        self._assert_table_exists(schema, table)

        # Step 2 — read columns (ordered by column_id, always)
        columns = self._read_columns(schema, table)

        # Step 3 — determine PK
        pk_col, pk_type = self._read_pk(schema, table, columns)

        # Step 4 — mark FK columns
        fk_cols = self._read_fk_columns(schema, table)
        for c in columns:
            if c.column_name in fk_cols:
                object.__setattr__(c, "is_fk", True)  # dataclass is mutable

        return TableMetadata(
            schema_name = schema,
            table_name  = table,
            pk_column   = pk_col,
            pk_type     = pk_type,
            columns     = columns,
        )

    def list_tables(self, schema_name: str) -> list[str]:
        """Return all table names in a schema, sorted."""
        schema = schema_name.upper()
        with self._conn.cursor() as cur:
            cur.execute(
                "SELECT object_name FROM all_objects "
                "WHERE owner = :owner AND object_type = 'TABLE' "
                "ORDER BY object_name",
                {"owner": schema},
            )
            return [row[0] for row in cur.fetchall()]

    # ── Private helpers ───────────────────────────────────────────────────────

    def _assert_table_exists(self, schema: str, table: str) -> None:
        """
        Whitelist-validate that the table exists in ALL_OBJECTS.
        Raises ValueError if not found — never interpolate user input directly.
        """
        with self._conn.cursor() as cur:
            cur.execute(
                """SELECT COUNT(*)
                   FROM   all_objects
                   WHERE  owner       = :owner
                   AND    object_name = :name
                   AND    object_type = 'TABLE'""",
                {"owner": schema, "name": table},
            )
            count = cur.fetchone()[0]  # type: ignore[index]

        if count == 0:
            raise ValueError(
                f"Table {schema}.{table} does not exist in ALL_OBJECTS. "
                "Check the schema name and table name."
            )
        log.debug("Verified table %s.%s exists.", schema, table)

    def _read_columns(self, schema: str, table: str) -> list[ColumnInfo]:
        """
        Read ALL_TAB_COLUMNS ordered by column_id (never rely on implicit order).
        Uses bind variables for schema and table name.
        """
        sql = """
            SELECT atc.column_id,
                   atc.column_name,
                   atc.data_type,
                   atc.data_length,
                   atc.data_precision,
                   atc.data_scale,
                   atc.nullable,
                   atc.data_default,
                   atc.char_used
            FROM   all_tab_columns atc
            WHERE  atc.owner      = :owner
            AND    atc.table_name = :tname
            ORDER  BY atc.column_id
        """
        with self._conn.cursor() as cur:
            cur.execute(sql, {"owner": schema, "tname": table})
            rows = cur.fetchall()

        if not rows:
            raise ValueError(
                f"No columns found for {schema}.{table}. "
                "Verify the table name and that your user has SELECT on ALL_TAB_COLUMNS."
            )

        columns: list[ColumnInfo] = []
        for row in rows:
            (col_id, col_name, data_type, data_length,
             data_prec, data_scale, nullable, data_default, char_used) = row

            columns.append(
                ColumnInfo(
                    column_id      = col_id,
                    column_name    = col_name,       # Oracle returns UPPER for unquoted
                    data_type      = data_type,
                    data_length    = data_length,
                    data_precision = data_prec,
                    data_scale     = data_scale,
                    nullable       = (nullable == "Y"),
                    is_pk          = False,           # set later
                    is_fk          = False,           # set later
                    has_default    = (data_default is not None),
                    char_used      = char_used,
                )
            )

        log.debug("Read %d columns from %s.%s", len(columns), schema, table)
        return columns

    def _read_pk(
        self,
        schema: str,
        table: str,
        columns: list[ColumnInfo],
    ) -> tuple[str, str]:
        """
        Find the first PK column and its type. Marks is_pk=True on that column.
        Falls back to the first column if no PK constraint found (warn).
        """
        sql = """
            SELECT acc.column_name
            FROM   all_constraints  ac
            JOIN   all_cons_columns acc
                       ON acc.constraint_name = ac.constraint_name
                      AND acc.owner           = ac.owner
            WHERE  ac.owner           = :owner
            AND    ac.table_name      = :tname
            AND    ac.constraint_type = 'P'
            ORDER  BY acc.position
        """
        with self._conn.cursor() as cur:
            cur.execute(sql, {"owner": schema, "tname": table})
            pk_rows = [r[0] for r in cur.fetchall()]

        if not pk_rows:
            log.warning(
                "No PK constraint found for %s.%s — using first column as pseudo-PK.",
                schema, table,
            )
            first_col = columns[0]
            object.__setattr__(first_col, "is_pk", True)
            return first_col.column_name, first_col.plsql_type

        pk_col_name = pk_rows[0]
        pk_col = next((c for c in columns if c.column_name == pk_col_name), None)
        if pk_col is None:
            raise RuntimeError(
                f"PK column {pk_col_name!r} not in ALL_TAB_COLUMNS for {schema}.{table}"
            )
        object.__setattr__(pk_col, "is_pk", True)
        return pk_col.column_name, pk_col.plsql_type

    def _read_fk_columns(self, schema: str, table: str) -> set[str]:
        """Return the set of column names that participate in a FK constraint."""
        sql = """
            SELECT DISTINCT acc.column_name
            FROM   all_constraints  ac
            JOIN   all_cons_columns acc
                       ON acc.constraint_name = ac.constraint_name
                      AND acc.owner           = ac.owner
            WHERE  ac.owner           = :owner
            AND    ac.table_name      = :tname
            AND    ac.constraint_type = 'R'
        """
        with self._conn.cursor() as cur:
            cur.execute(sql, {"owner": schema, "tname": table})
            return {r[0] for r in cur.fetchall()}
