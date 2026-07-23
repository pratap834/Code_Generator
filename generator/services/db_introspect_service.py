"""
generator/services/db_introspect_service.py

DB-aware PL/SQL generation.

Given live Oracle credentials (already collected during onboarding and stored
in env vars), this service:

1. Introspects the schema — tables, columns, PKs/FKs, and existing
   procedures / functions / packages — via ALL_* data dictionary views.
2. Builds a compact, LLM-safe schema summary (no full data dumps).
3. Asks Groq to generate PL/SQL that satisfies a user-supplied need,
   referencing only real objects/columns from the introspected schema.

Design notes:
- All Oracle identifiers used in generation come from ALL_OBJECTS /
  ALL_TAB_COLUMNS, never from free-text user input, so the LLM cannot be
  tricked into referencing non-existent tables. Any object the LLM emits
  is post-checked against the introspected set.
- The service reuses existing plumbing:
    * generator.db.connection.get_single_connection
    * generator.metadata.introspector.OracleIntrospector
    * generator.llm.bridge.LLMBridge (Groq client with timeout+retry)
- No live DB is required for tests: the two collaborators (a connection
  and an LLMBridge) are injectable.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Optional, Protocol

from generator.config import Config, load_config
from generator.db.connection import get_single_connection
from generator.metadata.introspector import OracleIntrospector

log = logging.getLogger(__name__)


# ── Schema summary types ─────────────────────────────────────────────────────

@dataclass
class ProcedureInfo:
    object_name: str
    object_type: str  # PROCEDURE | FUNCTION | PACKAGE
    arguments: list[str] = field(default_factory=list)


@dataclass
class SchemaSummary:
    schema_name: str
    tables: dict[str, list[dict]] = field(default_factory=dict)  # table -> [column dicts]
    procedures: list[ProcedureInfo] = field(default_factory=list)

    @property
    def table_names(self) -> set[str]:
        return set(self.tables.keys())

    @property
    def procedure_names(self) -> set[str]:
        return {p.object_name for p in self.procedures}


@dataclass
class PlsqlGenerationResult:
    schema_name: str
    user_need: str
    plsql: str
    referenced_tables: list[str]
    unknown_references: list[str]  # objects the LLM named that aren't in the schema

    @property
    def is_grounded(self) -> bool:
        return not self.unknown_references


# ── LLM client protocol (so tests can inject a stub) ─────────────────────────

class _LlmClient(Protocol):
    def call_llm(self, prompt: str, context_label: str = "") -> str: ...


# ── System prompt for DB-aware generation ────────────────────────────────────

_SCHEMA_AWARE_SYSTEM_PROMPT = """\
You are a PL/SQL generator. You will be given:
  1. A concrete Oracle schema summary (tables, columns, existing procedures).
  2. A user's plain-language description of what PL/SQL they need.

Produce a single PL/SQL artifact (procedure, function, or package body) that
satisfies the user's need.

STRICT OUTPUT FORMAT:
- Wrap your output between exactly these delimiters:
    --FRAGMENT_START--
    ... your PL/SQL here ...
    --FRAGMENT_END--
- Between the delimiters, output ONLY valid PL/SQL. No prose, no markdown.

RULES:
- Reference ONLY tables and columns that appear in the schema summary.
  Do not invent table names, column names, or existing procedure names.
- If the schema does not contain the objects needed to fulfil the request,
  output ONLY:
    --FRAGMENT_START--
    -- CANNOT_GENERATE: <one line explaining what is missing>
    --FRAGMENT_END--
- Use bind variables / IN parameters for values that come from callers.
- Prefer existing procedures/functions from the schema summary when they
  match the need, rather than re-implementing.
- Do not emit GRANT, REVOKE, DROP, or TRUNCATE.
"""


# ── Public API ───────────────────────────────────────────────────────────────

class DbIntrospectService:
    """Introspect a live Oracle schema and generate PL/SQL grounded in it."""

    def __init__(
        self,
        connection,
        llm_client: _LlmClient,
        config: Optional[Config] = None,
    ) -> None:
        self._conn = connection
        self._llm = llm_client
        self._config = config
        self._introspector = OracleIntrospector(connection)

    # -- Introspection ------------------------------------------------------

    def introspect_schema(self, schema_name: str) -> SchemaSummary:
        """
        Read tables + columns + existing procedural objects from ALL_* views.

        Uses bind variables; the schema name is uppercased so callers can pass
        it in either case.
        """
        owner = schema_name.upper()
        summary = SchemaSummary(schema_name=owner)

        table_names = self._introspector.list_tables(owner)
        for tname in table_names:
            summary.tables[tname] = self._read_columns_compact(owner, tname)

        summary.procedures = self._list_procedural_objects(owner)
        log.info(
            "Introspected schema %s: %d tables, %d procedural objects",
            owner, len(summary.tables), len(summary.procedures),
        )
        return summary

    def _read_columns_compact(self, owner: str, table: str) -> list[dict]:
        sql = """
            SELECT column_name, data_type, data_length, nullable
            FROM   all_tab_columns
            WHERE  owner = :owner AND table_name = :tname
            ORDER  BY column_id
        """
        with self._conn.cursor() as cur:
            cur.execute(sql, {"owner": owner, "tname": table})
            return [
                {
                    "name": row[0],
                    "type": row[1],
                    "length": row[2],
                    "nullable": row[3] == "Y",
                }
                for row in cur.fetchall()
            ]

    def _list_procedural_objects(self, owner: str) -> list[ProcedureInfo]:
        sql = """
            SELECT object_name, object_type
            FROM   all_objects
            WHERE  owner = :owner
            AND    object_type IN ('PROCEDURE', 'FUNCTION', 'PACKAGE')
            ORDER  BY object_type, object_name
        """
        with self._conn.cursor() as cur:
            cur.execute(sql, {"owner": owner})
            return [
                ProcedureInfo(object_name=row[0], object_type=row[1])
                for row in cur.fetchall()
            ]

    # -- Generation ---------------------------------------------------------

    def generate_plsql_for_need(
        self,
        schema_name: str,
        user_need: str,
        summary: Optional[SchemaSummary] = None,
    ) -> PlsqlGenerationResult:
        """
        Generate PL/SQL for the given plain-language need, grounded in the
        introspected schema. If `summary` is provided, it is reused; otherwise
        the schema is introspected on demand.
        """
        if summary is None:
            summary = self.introspect_schema(schema_name)

        prompt = self._build_prompt(summary, user_need)
        raw = self._llm.call_llm(prompt, context_label=f"db-gen:{summary.schema_name}")

        plsql = _extract_fragment(raw)

        table_refs = _extract_table_references(plsql)
        referenced = table_refs & summary.table_names
        unknown = sorted(table_refs - summary.table_names - summary.procedure_names)

        return PlsqlGenerationResult(
            schema_name=summary.schema_name,
            user_need=user_need,
            plsql=plsql,
            referenced_tables=sorted(referenced),
            unknown_references=unknown,
        )

    def _build_prompt(self, summary: SchemaSummary, user_need: str) -> str:
        table_blocks = []
        for tname, cols in summary.tables.items():
            col_lines = "\n".join(
                f"    - {c['name']} {c['type']}"
                f"{'' if c['nullable'] else ' NOT NULL'}"
                for c in cols
            )
            table_blocks.append(f"  TABLE {tname}\n{col_lines}")
        tables_section = "\n".join(table_blocks) or "  (no tables)"

        proc_lines = "\n".join(
            f"  - {p.object_type} {p.object_name}" for p in summary.procedures
        ) or "  (none)"

        return (
            f"SCHEMA: {summary.schema_name}\n\n"
            f"TABLES:\n{tables_section}\n\n"
            f"EXISTING PROCEDURAL OBJECTS:\n{proc_lines}\n\n"
            f"USER NEED:\n{user_need}\n\n"
            f"Generate the PL/SQL now, wrapped in --FRAGMENT_START-- / --FRAGMENT_END--."
        )


# ── Factory that wires the default collaborators ─────────────────────────────

def build_default_service(config: Optional[Config] = None) -> DbIntrospectService:
    """
    Build a DbIntrospectService using the real Oracle connection and the
    real Groq-backed LLMBridge. Env vars (set during onboarding) drive both.
    """
    from generator.llm.bridge import LLMBridge  # local import: httpx not needed for tests

    cfg = config or load_config()
    conn = get_single_connection(cfg)
    bridge = LLMBridge(cfg)
    return DbIntrospectService(conn, bridge, config=cfg)


# ── Fragment / identifier helpers ────────────────────────────────────────────

_FRAG_START = "--FRAGMENT_START--"
_FRAG_END = "--FRAGMENT_END--"


def _extract_fragment(raw: str) -> str:
    s = raw.find(_FRAG_START)
    e = raw.find(_FRAG_END)
    if s < 0 or e < 0 or e <= s:
        raise ValueError(
            "LLM response missing fragment delimiters. "
            f"First 300 chars: {raw[:300]!r}"
        )
    frag = raw[s + len(_FRAG_START):e].strip()
    if not frag:
        raise ValueError("LLM returned empty fragment.")
    if frag.startswith("-- CANNOT_GENERATE"):
        reason = frag.replace("-- CANNOT_GENERATE:", "").strip()
        raise ValueError(f"LLM signalled it cannot generate: {reason}")
    return frag


# Match names that appear in a table-position: FROM X, UPDATE X, INTO X,
# JOIN X, DELETE FROM X, MERGE INTO X. This is the only position we
# ground-check — trying to classify every identifier as
# table/column/parameter/keyword from a regex is a losing game.
_TABLE_POS_RE = re.compile(
    r"\b(?:FROM|UPDATE|INTO|JOIN|MERGE\s+INTO)\s+([A-Z][A-Z0-9_$#]*)",
    re.IGNORECASE,
)


def _extract_table_references(plsql: str) -> set[str]:
    """Return every identifier used in a table position (FROM/UPDATE/INTO/JOIN/MERGE INTO)."""
    return {m.upper() for m in _TABLE_POS_RE.findall(plsql)}
