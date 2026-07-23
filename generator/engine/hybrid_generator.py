"""
generator/engine/hybrid_generator.py
Phase 5 hybrid merge of deterministic templates and validated LLM fragments.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional, Sequence, TYPE_CHECKING

from generator.config import Config
from generator.db.base_repository import BaseRepository
from generator.engine.template_engine import TemplateEngine
from generator.llm.bridge import LLMBridge
from generator.models import BusinessRule, ColumnInfo, GeneratedCodeLog, TableMetadata
from generator.validation.fragment_validator import FragmentValidator

if TYPE_CHECKING:
    from generator.metadata.introspector import OracleIntrospector

log = logging.getLogger(__name__)


@dataclass
class HybridGenerationResult:
    sql_text: str
    output_path: Path
    generation_status: str
    rules_applied: list[int]
    failed_rules: list[int]


def _default_lookup_resolver(rule: BusinessRule, table_meta: TableMetadata) -> list[str]:
    """
    FIX: previously the default was `lambda rule, meta: []`, a silent,
    unconditional empty list. Any caller that forgot to pass its own
    resolver — which included the `generate-offline` CLI command — got a
    generator that could structurally never approve a freeform rule
    requiring a lookup on another table, no matter what the user asked for.
    Confirmed against output/llm_audit.jsonl: the LLM correctly proposed a
    JOBS lookup for a "salary vs. job max" rule, got denylisted twice, then
    produced a fragment that compiled but didn't implement the rule at all.

    The new default reads the answer the user actually gave for this rule
    (BusinessRule.related_tables, set at intake time in cli.py) instead of
    silently assuming "none". Callers can still override with a fully custom
    resolver via the constructor if they need something more dynamic.
    """
    return rule.related_tables_list


class HybridGenerator:
    def __init__(
        self,
        config: Config,
        repo: BaseRepository,
        llm_bridge: LLMBridge,
        introspector: Optional["OracleIntrospector"] = None,
        connection_provider: Optional[Callable[[], object]] = None,
        allowed_lookup_tables_resolver: Optional[Callable[[BusinessRule, TableMetadata], Sequence[str]]] = None,
    ) -> None:
        self._config = config
        self._repo = repo
        self._template_engine = TemplateEngine(config, repo, introspector)
        self._llm = llm_bridge
        self._validator = FragmentValidator(config, llm_bridge, connection_provider)
        self._allowed_lookup_tables_resolver = allowed_lookup_tables_resolver or _default_lookup_resolver

    def generate_hybrid(self, table_name: str, dept_code: str, schema_name: Optional[str] = None) -> str:
        result = self.render_hybrid(table_name, dept_code, schema_name=schema_name)
        self._repo.log_generation(
            GeneratedCodeLog(
                log_id=None,
                table_name=table_name.upper(),
                schema_name=(schema_name or self._config.oracle_target_schema).upper(),
                dept_code=dept_code,
                generation_method="HYBRID",
                generated_file=str(result.output_path),
                generation_status=result.generation_status,
                rules_applied=",".join(str(rule_id) for rule_id in result.rules_applied),
                error_detail=(",".join(str(rule_id) for rule_id in result.failed_rules) or None),
            )
        )
        return str(result.output_path)

    def generate_hybrid_from_metadata(
        self,
        table_meta: TableMetadata,
        dept_code: str,
        structured_rules: Optional[list[BusinessRule]] = None,
        freeform_rules: Optional[list[BusinessRule]] = None,
    ) -> str:
        result = self.render_hybrid_from_metadata(
            table_meta,
            dept_code,
            structured_rules=structured_rules,
            freeform_rules=freeform_rules,
        )
        self._repo.log_generation(
            GeneratedCodeLog(
                log_id=None,
                table_name=table_meta.table_name,
                schema_name=table_meta.schema_name,
                dept_code=dept_code,
                generation_method="HYBRID",
                generated_file=str(result.output_path),
                generation_status=result.generation_status,
                rules_applied=",".join(str(rule_id) for rule_id in result.rules_applied),
                error_detail=(",".join(str(rule_id) for rule_id in result.failed_rules) or None),
            )
        )
        return str(result.output_path)

    def render_hybrid(self, table_name: str, dept_code: str, schema_name: Optional[str] = None) -> HybridGenerationResult:
        table_meta = self._template_engine.get_table_metadata(table_name, schema_name=schema_name)
        structured_rules = self._repo.get_rules(table_name, dept_code, rule_type="STRUCTURED", active_only=True)
        freeform_rules = self._repo.get_rules(table_name, dept_code, rule_type="FREEFORM", active_only=True)

        return self.render_hybrid_from_metadata(
            table_meta,
            dept_code,
            structured_rules=structured_rules,
            freeform_rules=freeform_rules,
        )

    def render_hybrid_from_metadata(
        self,
        table_meta: TableMetadata,
        dept_code: str,
        structured_rules: Optional[list[BusinessRule]] = None,
        freeform_rules: Optional[list[BusinessRule]] = None,
    ) -> HybridGenerationResult:
        structured_rules = structured_rules or []
        freeform_rules = freeform_rules or []

        custom_fragments: list[str] = []
        applied_rule_ids: list[int] = []
        failed_rule_ids: list[int] = []

        for rule in freeform_rules:
            relevant_columns = self._select_relevant_columns(rule, table_meta)
            allowed_lookup_tables = list(self._allowed_lookup_tables_resolver(rule, table_meta))
            prompt = self._llm.build_rule_prompt(rule, relevant_columns, allowed_lookup_tables)
            try:
                validation_result = self._validator.validate_with_retry(
                    prompt,
                    table_meta,
                    rule,
                    allowed_lookup_tables,
                )
            except Exception as exc:
                failed_rule_ids.append(rule.rule_id)
                error_detail = f"LLM generation failed: {exc}"
                self._repo.mark_needs_review(rule.rule_id, error_detail)
                custom_fragments.append(
                    f"    -- TODO: manual review required for rule #{rule.rule_id} ({rule.rule_name})\n"
                    f"    -- {rule.rule_description}\n"
                    f"    -- Reason: {error_detail}\n\n"
                )
                continue

            if validation_result.is_valid and validation_result.safe_fragment:
                custom_fragments.append(
                    f"    -- Rule #{rule.rule_id}: {rule.rule_name} [LLM-GENERATED]\n"
                    f"    -- Source: {rule.rule_description}\n"
                    f"    {validation_result.safe_fragment}\n\n"
                )
                applied_rule_ids.append(rule.rule_id)
                self._repo.save_validated_fragment(rule.rule_id, validation_result.safe_fragment)
                continue

            failed_rule_ids.append(rule.rule_id)
            self._repo.mark_needs_review(rule.rule_id, validation_result.error_detail or "Validation failed")
            custom_fragments.append(
                f"    -- TODO: manual review required for rule #{rule.rule_id} ({rule.rule_name})\n"
                f"    -- {rule.rule_description}\n\n"
            )

        custom_validation = "".join(custom_fragments)
        sql_text = self._template_engine.render_validation_proc_str_from_metadata(
            table_meta,
            dept_code,
            custom_validation=custom_validation,
            structured_rules=structured_rules,
            generation_method="HYBRID",
        )
        output_path = self._write_hybrid_output(sql_text, table_meta, dept_code)
        generation_status = "SUCCESS" if not failed_rule_ids else "PARTIAL"
        return HybridGenerationResult(
            sql_text=sql_text,
            output_path=output_path,
            generation_status=generation_status,
            rules_applied=applied_rule_ids,
            failed_rules=failed_rule_ids,
        )

    def _select_relevant_columns(self, rule: BusinessRule, table_meta: TableMetadata) -> list[ColumnInfo]:
        """
        FIX: the original implementation only matched a column if its exact
        full name (e.g. "JOB_ID") appeared as a literal substring of the
        rule's name+description+condition text. A rule described as
        "salary cannot exceed the maximum for the employee's job" contains
        "job" but never the literal string "JOB_ID", so JOB_ID was silently
        excluded from the Groq prompt even though the rule fundamentally
        needed it to perform the lookup it described. Confirmed directly
        against llm_audit.jsonl: the RELEVANT COLUMNS block sent to Groq for
        that rule only ever listed SALARY.

        This version also matches on individual word-tokens of the column
        name (so "JOB_ID" matches because "JOB" appears in the rule text),
        and always includes the table's FK columns and PK column, since
        those are the columns most likely to be needed for any lookup-style
        rule regardless of whether their exact name shows up in the prose.
        """
        text_upper = " ".join(
            [rule.rule_name, rule.rule_description, rule.rule_condition or ""]
        ).upper()
        text_tokens = set(re.findall(r"[A-Z0-9]+", text_upper))

        selected: list[ColumnInfo] = []
        seen_ids: set[int] = set()

        def add(col: ColumnInfo) -> None:
            if col.column_id not in seen_ids:
                selected.append(col)
                seen_ids.add(col.column_id)

        for col in table_meta.columns:
            # Full-name substring match (original behavior, kept as-is).
            if col.column_name in text_upper:
                add(col)
                continue
            # New: token-level match, e.g. "JOB_ID" column matches rule text
            # containing the standalone word "JOB".
            col_tokens = set(col.column_name.split("_"))
            if col_tokens & text_tokens:
                add(col)

        # Always include FK columns and the PK column — a lookup-style rule
        # almost always needs to join through one of these even when the
        # rule's prose doesn't happen to mention its exact name.
        for col in table_meta.columns:
            if col.is_fk or col.is_pk:
                add(col)

        if selected:
            return selected

        # Fallback: at minimum, give the LLM the PK columns so it has some
        # anchor, matching the original fallback behavior.
        return [col for col in table_meta.columns if col.is_pk]

    def _write_hybrid_output(self, sql_text: str, table_meta: TableMetadata, dept_code: str) -> Path:
        filename = f"{table_meta.validation_proc_name}_{dept_code}_HYBRID.sql"
        path = self._config.output_dir / filename
        path.write_text(sql_text, encoding="utf-8")
        return path