"""
generator/validation/fragment_validator.py
Phase 4 validation for LLM-generated PL/SQL fragments.

Responsibilities:
- Reject fragments containing forbidden keywords or unsafe references
- Parse-only validate fragments by wrapping them in an anonymous block and
  parsing through Oracle with DBMS_SQL (no execution)
- Retry once via Groq fixup when the first validation attempt fails
- Emit structured audit records for every LLM interaction and validation result

This is the safety gate between Phase 3 (LLM Bridge) and Phase 5 (Merge Logic):
nothing an LLM produces reaches a generated .sql file without passing through
validate_with_retry() first. Two independent checks run on every fragment —
a denylist (keyword/reference check, no Oracle needed) and a parse-only
syntax check (needs a live Oracle connection; falls back to a lightweight
local heuristic check if none is configured, e.g. for offline/no-DB testing).
Failing either check counts as failing validation — neither check alone is
treated as sufficient.
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterable, Optional, Sequence, TYPE_CHECKING

try:
    import oracledb
except ImportError:  # pragma: no cover - offline mode can run without Oracle libs
    oracledb = None  # type: ignore[assignment]

if TYPE_CHECKING:
    import oracledb as oracledb_type

from generator.config import Config
from generator.llm.bridge import LLMBridge
from generator.models import BusinessRule, TableMetadata, ValidationResult

_DENYLIST = re.compile(
    r"\b("
    r"CREATE\s+(OR\s+REPLACE\s+)?(PACKAGE|PROCEDURE|TRIGGER|TABLE|FUNCTION|TYPE|VIEW|SEQUENCE)"
    r"|ALTER\s+|DROP\s+|TRUNCATE\s+|GRANT\s+|REVOKE\s+|EXECUTE\s+IMMEDIATE"
    r"|MERGE\s+INTO|INSERT\s+INTO|UPDATE\s+|DELETE\s+FROM|COMMIT\b|ROLLBACK\b"
    r")\b",
    re.IGNORECASE,
)
_PACKAGE_DENYLIST = re.compile(r"\b(DBMS_|UTL_)\w+", re.IGNORECASE)
_TABLE_REF_RE = re.compile(
    r"\b(?:from|join|update|into|merge\s+into|delete\s+from)\s+([A-Za-z0-9_\"\.]+)",
    re.IGNORECASE,
)


@dataclass
class LLMAuditRecord:
    timestamp_utc: str
    table_name: str
    dept_code: str
    rule_id: int
    rule_name: str
    attempt: int
    prompt: str
    raw_response: str = ""
    extracted_fragment: str = ""
    validation_status: str = ""
    validation_error: str = ""
    model: str = ""
    allowed_tables: Sequence[str] = ()


class StructuredLLMAuditSink:
    """Appends one JSON line per validation attempt to output/llm_audit.jsonl."""

    def __init__(self, output_dir: Path) -> None:
        self._path = Path(output_dir) / "llm_audit.jsonl"
        self._path.parent.mkdir(parents=True, exist_ok=True)

    def write(self, record: LLMAuditRecord) -> None:
        payload = asdict(record)
        payload["allowed_tables"] = list(record.allowed_tables)
        with self._path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(payload, ensure_ascii=True))
            handle.write("\n")

    @property
    def path(self) -> Path:
        return self._path


class FragmentValidator:
    """Phase 4 validator for untrusted LLM fragments."""

    def __init__(
        self,
        config: Config,
        llm_bridge: LLMBridge,
        connection_provider: Optional[Callable[[], "oracledb_type.Connection"]] = None,
        audit_sink: Optional[StructuredLLMAuditSink] = None,
    ) -> None:
        self._config = config
        self._llm = llm_bridge
        self._connection_provider = connection_provider
        self._audit_sink = audit_sink or StructuredLLMAuditSink(config.output_dir)

    def validate_fragment(
        self,
        fragment: str,
        table_meta: TableMetadata,
        rule: BusinessRule,
        allowed_lookup_tables: Optional[Sequence[str]] = None,
        *,
        attempt: int = 1,
        prompt: str = "",
        raw_response: str = "",
    ) -> ValidationResult:
        allowed_tables = self._normalize_table_names(
            [table_meta.table_name, *(allowed_lookup_tables or [])]
        )

        deny_error = self._denylist_check(fragment, allowed_tables)
        if deny_error is not None:
            self._audit(rule, table_meta, attempt, prompt, raw_response, fragment, "FAILED_DENYLIST", deny_error, allowed_tables)
            return ValidationResult(
                is_valid=False,
                status="FAILED_DENYLIST",
                error_detail=deny_error,
            )

        parse_error = self._parse_only_validate(fragment)
        if parse_error is not None:
            self._audit(rule, table_meta, attempt, prompt, raw_response, fragment, "FAILED_SYNTAX", parse_error, allowed_tables)
            return ValidationResult(
                is_valid=False,
                status="FAILED_SYNTAX",
                error_detail=parse_error,
            )

        self._audit(rule, table_meta, attempt, prompt, raw_response, fragment, "ACCEPTED", "", allowed_tables)
        return ValidationResult(
            is_valid=True,
            status="ACCEPTED",
            safe_fragment=fragment,
        )

    def validate_with_retry(
        self,
        prompt: str,
        table_meta: TableMetadata,
        rule: BusinessRule,
        allowed_lookup_tables: Optional[Sequence[str]] = None,
    ) -> ValidationResult:
        """
        Call the LLM, validate the result. On failure, feed the specific
        error back to the LLM for one fixup attempt, then validate again.
        Two failures → FAILED_RETRY, caller (HybridGenerator, Phase 5) is
        responsible for marking the rule NEEDS_MANUAL_REVIEW and excluding
        it from the generated output — this method never silently accepts
        a fragment that failed validation twice.
        """
        raw_response = self._llm.call_llm(prompt, context_label=f"{table_meta.table_name}:{rule.rule_id}")

        first = self.validate_fragment(
            raw_response,
            table_meta,
            rule,
            allowed_lookup_tables,
            attempt=1,
            prompt=prompt,
            raw_response=raw_response,
        )
        if first.is_valid:
            return first

        fixup_response = self._llm.call_llm_with_fixup(
            prompt,
            first.error_detail or "Validation failed",
            context_label=f"{table_meta.table_name}:{rule.rule_id}",
        )
        second = self.validate_fragment(
            fixup_response,
            table_meta,
            rule,
            allowed_lookup_tables,
            attempt=2,
            prompt=prompt,
            raw_response=fixup_response,
        )
        if second.is_valid:
            return second

        return ValidationResult(
            is_valid=False,
            status="FAILED_RETRY",
            error_detail=second.error_detail or first.error_detail,
        )

    def _parse_only_validate(self, fragment: str) -> Optional[str]:
        """
        Syntax-only check via DBMS_SQL.PARSE — never executes the fragment.
        Falls back to a lightweight local heuristic check if no Oracle
        connection is configured (e.g. running fully offline).
        """
        if self._connection_provider is None:
            return self._local_parse_check(fragment)

        block = self._wrap_fragment(fragment)
        conn = self._connection_provider()
        try:
            with conn.cursor() as cur:
                cursor_id = cur.callfunc("dbms_sql.open_cursor", oracledb.NUMBER)
                try:
                    cur.callproc("dbms_sql.parse", [cursor_id, block, 1])
                finally:
                    try:
                        cur.callproc("dbms_sql.close_cursor", [cursor_id])
                    except oracledb.Error:
                        pass
        except oracledb.Error as exc:
            return self._format_oracle_error(exc)
        finally:
            try:
                conn.close()
            except Exception:
                pass
        return None

    def _local_parse_check(self, fragment: str) -> Optional[str]:
        """
        Lightweight fallback when no Oracle connection is available for a
        real parse check. Not a substitute for the real DBMS_SQL.PARSE
        check — this only catches gross malformation (empty fragment,
        unbalanced parens, missing error-raise) so offline testing isn't
        completely unguarded, not full PL/SQL syntax validation.
        """
        text = fragment.strip()
        if not text:
            return "Fragment is empty."
        if text.count("(") != text.count(")"):
            return "Fragment has unbalanced parentheses."
        if "RAISE_APPLICATION_ERROR" not in text.upper():
            return "Fragment must raise a business-rule error."
        return None

    def _wrap_fragment(self, fragment: str) -> str:
        """Wraps a bare condition/IF-block/comment into a valid anonymous block."""
        stripped = fragment.strip().rstrip(";")
        upper = stripped.lstrip().upper()

        if upper.startswith("BEGIN"):
            return stripped + ";"
        if upper.startswith("IF ") or upper.startswith("IF("):
            return f"begin\n{stripped};\nend;"
        if upper.startswith("--"):
            return f"begin\n{stripped};\nend;"

        return (
            "declare\n"
            "    l_ok boolean;\n"
            "begin\n"
            f"    if ({stripped}) then\n"
            "        l_ok := true;\n"
            "    end if;\n"
            "end;"
        )

    def _denylist_check(self, fragment: str, allowed_tables: Sequence[str]) -> Optional[str]:
        """
        Independent of the parse check — runs even on fragments that would
        otherwise compile cleanly. Rejects DDL/DML keywords, DBMS_/UTL_
        package calls, and any table reference not explicitly in
        allowed_tables (the target table plus whatever the rule's
        related_tables field permitted).
        """
        match = _DENYLIST.search(fragment)
        if match:
            return f"Fragment contains prohibited keyword {match.group(0)!r}."
        match = _PACKAGE_DENYLIST.search(fragment)
        if match:
            return f"Fragment references prohibited package call {match.group(0)!r}."

        refs = self._extract_table_refs(fragment)
        disallowed = refs - set(allowed_tables)
        if disallowed:
            return (
                "Fragment references tables outside the allowed context: "
                + ", ".join(sorted(disallowed))
            )
        return None

    def _extract_table_refs(self, fragment: str) -> set[str]:
        refs: set[str] = set()
        for raw in _TABLE_REF_RE.findall(fragment):
            token = raw.strip().rstrip(",)")
            token = token.split(".")[-1]
            token = token.strip('"').upper()
            if token:
                refs.add(token)
        return refs

    def _normalize_table_names(self, names: Iterable[str]) -> list[str]:
        return [name.strip().strip('"').upper() for name in names if name and name.strip()]

    def _audit(
        self,
        rule: BusinessRule,
        table_meta: TableMetadata,
        attempt: int,
        prompt: str,
        raw_response: str,
        fragment: str,
        status: str,
        error: str,
        allowed_tables: Sequence[str],
    ) -> None:
        record = LLMAuditRecord(
            timestamp_utc=datetime.now(timezone.utc).isoformat(),
            table_name=table_meta.table_name,
            dept_code=rule.dept_code,
            rule_id=rule.rule_id,
            rule_name=rule.rule_name,
            attempt=attempt,
            prompt=prompt,
            raw_response=raw_response,
            extracted_fragment=fragment,
            validation_status=status,
            validation_error=error,
            model=self._config.groq_model,
            allowed_tables=allowed_tables,
        )
        self._audit_sink.write(record)

    def _format_oracle_error(self, exc: "oracledb.Error") -> str:
        if getattr(exc, "args", None):
            return str(exc.args[0])
        return str(exc)