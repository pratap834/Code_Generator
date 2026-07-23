"""
generator/engine/template_engine.py
Path A — Jinja2-based deterministic PL/SQL generator.

Responsibilities:
- Render Jinja2 templates with Oracle metadata + business rules
- Write generated .sql files to output/ directory
- Never call the Groq API (Path A is offline)
- Enforce department scope before rendering (validates via repository)
- Truncate generated object names to config.max_identifier_len chars with a warning

Design note: custom_validation is always a plain string passed in.
  For Path A (template only): empty string → the slot comment in the template shows.
  For Path B (hybrid):       the merged fragment string is passed by HybridGenerator.

FIX (Phase 2 completion): this version adds the *_from_metadata variants
(generate_crud_package_from_metadata, generate_trigger_from_metadata,
generate_validation_proc_from_metadata, render_validation_proc_str_from_metadata).
These render directly from an already-built TableMetadata object with no Oracle
lookup — required by the offline JSON input path (generator/offline_input.py)
and by Phase 5's hybrid generator when it's driven from offline input rather
than a live Oracle connection. Without these, only the Oracle-introspection-driven
path worked, and `python main.py generate-offline` had nothing to call.
The constructor's `introspector` param is now Optional so TemplateEngine can be
built without a live Oracle connection at all when only the *_from_metadata
methods are going to be used.
"""

from __future__ import annotations

import logging
import textwrap
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional, TYPE_CHECKING

from jinja2 import Environment, FileSystemLoader, StrictUndefined

from generator import __version__
from generator.config import Config
from generator.db.base_repository import BaseRepository
from generator.models import BusinessRule, TableMetadata

if TYPE_CHECKING:
    from generator.metadata.introspector import OracleIntrospector

log = logging.getLogger(__name__)

# Templates directory (relative to this file's package root)
_TEMPLATES_DIR = Path(__file__).parent.parent / "templates"


class TemplateEngine:
    """
    Path A code generator.
    Reads Oracle metadata via OracleIntrospector, renders Jinja2 templates,
    writes .sql files to the output directory.
    """

    def __init__(
        self,
        config:      Config,
        repo:        BaseRepository,
        introspector: Optional["OracleIntrospector"] = None,
    ) -> None:
        self._config      = config
        self._repo        = repo
        self._introspector = introspector

        self._jinja = Environment(
            loader        = FileSystemLoader(str(_TEMPLATES_DIR)),
            autoescape    = False,       # SQL — no HTML escaping
            trim_blocks   = True,        # Don't emit newline after {% ... %}
            lstrip_blocks = True,        # Strip leading whitespace before {% %}
            undefined     = StrictUndefined,  # Raise on missing template variables
            keep_trailing_newline = True,
        )
        # Custom Jinja2 filters
        self._jinja.filters["truncate_ident"] = self._truncate_ident

    # ── Public API ────────────────────────────────────────────────────────────

    def get_table_metadata(self, table_name: str, schema_name: Optional[str] = None) -> TableMetadata:
        """
        Introspect Oracle for one table.
        schema_name defaults to config.oracle_target_schema.
        """
        if self._introspector is None:
            raise ValueError("Oracle introspection is not configured; use the metadata-driven render methods.")
        schema = (schema_name or self._config.oracle_target_schema).upper()
        return self._introspector.get_table_metadata(table_name.upper(), schema)

    def generate_crud_package(
        self,
        table_name:  str,
        dept_code:   str,
        schema_name: Optional[str] = None,
    ) -> str:
        """
        Render the CRUD package template (spec + body) and write to output/.
        Returns the path to the written .sql file.
        Department scope is validated before rendering.
        """
        table_meta, reg = self._validate_scope(table_name, dept_code, schema_name)
        self._warn_name_length(table_meta.pkg_name, "CRUD package")

        context = {
            "table_meta":         table_meta,
            "dept_code":          dept_code,
            "generated_at":       _now(),
            "generator_version":  __version__,
        }
        sql_text = self._render("crud_package.sql.j2", context)
        out_path = self._write_output(
            sql_text,
            filename=f"{table_meta.pkg_name}_{dept_code}.sql",
        )
        log.info("CRUD package written → %s", out_path)
        return str(out_path)

    def generate_crud_package_from_metadata(self, table_meta: TableMetadata, dept_code: str) -> str:
        """Render CRUD SQL directly from supplied metadata, with no Oracle lookup."""
        self._warn_name_length(table_meta.pkg_name, "CRUD package")
        context = {
            "table_meta":        table_meta,
            "dept_code":         dept_code,
            "generated_at":      _now(),
            "generator_version": __version__,
        }
        sql_text = self._render("crud_package.sql.j2", context)
        out_path = self._write_output(sql_text, filename=f"{table_meta.pkg_name}_{dept_code}.sql")
        log.info("CRUD package written → %s", out_path)
        return str(out_path)

    def generate_trigger(
        self,
        table_name:  str,
        dept_code:   str,
        schema_name: Optional[str] = None,
    ) -> str:
        """Render the audit trigger template and write to output/."""
        table_meta, reg = self._validate_scope(table_name, dept_code, schema_name)
        self._warn_name_length(table_meta.trigger_name, "audit trigger")

        context = {
            "table_meta":        table_meta,
            "dept_code":         dept_code,
            "generated_at":      _now(),
            "generator_version": __version__,
        }
        sql_text = self._render("audit_trigger.sql.j2", context)
        out_path = self._write_output(
            sql_text,
            filename=f"{table_meta.trigger_name}_{dept_code}.sql",
        )
        log.info("Audit trigger written → %s", out_path)
        return str(out_path)

    def generate_trigger_from_metadata(self, table_meta: TableMetadata, dept_code: str) -> str:
        """Render the audit trigger directly from supplied metadata."""
        self._warn_name_length(table_meta.trigger_name, "audit trigger")
        context = {
            "table_meta":        table_meta,
            "dept_code":         dept_code,
            "generated_at":      _now(),
            "generator_version": __version__,
        }
        sql_text = self._render("audit_trigger.sql.j2", context)
        out_path = self._write_output(sql_text, filename=f"{table_meta.trigger_name}_{dept_code}.sql")
        log.info("Audit trigger written → %s", out_path)
        return str(out_path)

    def generate_validation_proc(
        self,
        table_name:         str,
        dept_code:          str,
        schema_name:        Optional[str] = None,
        custom_validation:  str = "",
        rules:              Optional[List[BusinessRule]] = None,
        generation_method:  str = "TEMPLATE",
    ) -> str:
        """
        Render the validation procedure template and write to output/.
        custom_validation: the LLM fragment block (passed by HybridGenerator in Phase 5).
                           Empty string → Path A only (no LLM slot filled).
        """
        table_meta, reg = self._validate_scope(table_name, dept_code, schema_name)
        self._warn_name_length(table_meta.validation_proc_name, "validation procedure")

        # Fetch STRUCTURED rules if not supplied
        if rules is None:
            rules = self._repo.get_rules(
                table_name, dept_code, rule_type="STRUCTURED", active_only=True
            )

        structured_rules = [r for r in rules if r.rule_type == "STRUCTURED"]
        rules_summary = ", ".join(
            f"#{r.rule_id} {r.rule_name}" for r in rules
        ) or "none"

        context = {
            "table_meta":        table_meta,
            "dept_code":         dept_code,
            "generated_at":      _now(),
            "generator_version": __version__,
            "structured_rules":  structured_rules,
            "custom_validation": custom_validation,
            "generation_method": generation_method,
            "rules_summary":     rules_summary,
        }
        sql_text = self._render("validation_proc.sql.j2", context)
        out_path = self._write_output(
            sql_text,
            filename=f"{table_meta.validation_proc_name}_{dept_code}.sql",
        )
        log.info("Validation procedure written → %s", out_path)
        return str(out_path)

    def generate_validation_proc_from_metadata(
        self,
        table_meta: TableMetadata,
        dept_code: str,
        custom_validation: str = "",
        structured_rules: Optional[List[BusinessRule]] = None,
        generation_method: str = "TEMPLATE",
    ) -> str:
        """Render the validation procedure directly from supplied metadata."""
        self._warn_name_length(table_meta.validation_proc_name, "validation procedure")
        rules = structured_rules or []
        rules_summary = ", ".join(f"#{r.rule_id} {r.rule_name}" for r in rules) or "none"

        context = {
            "table_meta":        table_meta,
            "dept_code":         dept_code,
            "generated_at":      _now(),
            "generator_version": __version__,
            "structured_rules":  rules,
            "custom_validation": custom_validation,
            "generation_method": generation_method,
            "rules_summary":     rules_summary,
        }
        sql_text = self._render("validation_proc.sql.j2", context)
        out_path = self._write_output(sql_text, filename=f"{table_meta.validation_proc_name}_{dept_code}.sql")
        log.info("Validation procedure written → %s", out_path)
        return str(out_path)

    def render_validation_proc_str(
        self,
        table_name:        str,
        dept_code:         str,
        schema_name:       Optional[str] = None,
        custom_validation: str = "",
        rules:             Optional[List[BusinessRule]] = None,
        generation_method: str = "TEMPLATE",
    ) -> tuple[str, TableMetadata]:
        """
        Like generate_validation_proc but returns the SQL string + metadata
        without writing to disk. Used by HybridGenerator for composing the
        final merged .sql file.
        """
        table_meta, reg = self._validate_scope(table_name, dept_code, schema_name)
        if rules is None:
            rules = self._repo.get_rules(
                table_name, dept_code, rule_type="STRUCTURED", active_only=True
            )
        structured_rules = [r for r in rules if r.rule_type == "STRUCTURED"]
        rules_summary = ", ".join(f"#{r.rule_id} {r.rule_name}" for r in rules) or "none"

        context = {
            "table_meta":        table_meta,
            "dept_code":         dept_code,
            "generated_at":      _now(),
            "generator_version": __version__,
            "structured_rules":  structured_rules,
            "custom_validation": custom_validation,
            "generation_method": generation_method,
            "rules_summary":     rules_summary,
        }
        return self._render("validation_proc.sql.j2", context), table_meta

    def render_validation_proc_str_from_metadata(
        self,
        table_meta: TableMetadata,
        dept_code: str,
        custom_validation: str = "",
        structured_rules: Optional[List[BusinessRule]] = None,
        generation_method: str = "TEMPLATE",
    ) -> str:
        rules = structured_rules or []
        rules_summary = ", ".join(f"#{r.rule_id} {r.rule_name}" for r in rules) or "none"
        context = {
            "table_meta":        table_meta,
            "dept_code":         dept_code,
            "generated_at":      _now(),
            "generator_version": __version__,
            "structured_rules":  rules,
            "custom_validation": custom_validation,
            "generation_method": generation_method,
            "rules_summary":     rules_summary,
        }
        return self._render("validation_proc.sql.j2", context)

    # ── Private helpers ───────────────────────────────────────────────────────

    def _validate_scope(
        self, table_name: str, dept_code: str, schema_name: Optional[str]
    ) -> tuple[TableMetadata, object]:
        """
        Enforce department scope: the table must be registered for dept_code
        in the control store. If not → raise, don't generate.
        """
        reg = self._repo.get_table_registration(table_name, dept_code)
        if reg is None:
            raise ValueError(
                f"Table {table_name!r} is not registered for department {dept_code!r}. "
                "Run: python main.py register-table --table ... --dept ..."
            )
        schema = schema_name or reg.schema_name or self._config.oracle_target_schema
        table_meta = self._introspector.get_table_metadata(table_name.upper(), schema.upper())
        return table_meta, reg

    def _render(self, template_name: str, context: dict) -> str:
        template = self._jinja.get_template(template_name)
        return template.render(**context)

    def _write_output(self, sql_text: str, filename: str) -> Path:
        out_path = self._config.output_dir / filename
        out_path.write_text(sql_text, encoding="utf-8")
        return out_path

    def _truncate_ident(self, name: str) -> str:
        """Jinja2 filter: truncate an Oracle identifier to max_identifier_len."""
        if len(name) > self._config.max_identifier_len:
            truncated = name[: self._config.max_identifier_len]
            log.warning(
                "Identifier %r truncated to %r (%d chars) to fit Oracle limit of %d.",
                name, truncated, len(truncated), self._config.max_identifier_len,
            )
            return truncated
        return name

    def _warn_name_length(self, name: str, kind: str) -> None:
        if len(name) > self._config.max_identifier_len:
            log.warning(
                "%s name %r is %d chars — exceeds %d-char Oracle limit; will be truncated.",
                kind, name, len(name), self._config.max_identifier_len,
            )


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")