"""
generator/cli.py
Simple command line entrypoint for the generator.

All generation orchestration has been extracted to generator/services/generation_service.py.
This file is responsible only for CLI interaction: prompting the user, loading
files, and displaying results.  It calls the service layer for all generation.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Optional, Sequence

import click

from generator.config import load_config
from generator.db.sqlite_repository import SqliteRepository
from generator.engine.template_engine import TemplateEngine
from generator.offline_input import OfflineProjectInput, load_offline_input, write_offline_input
from generator.models import BusinessRule, ColumnInfo, TableMetadata
from generator.services import generation_service

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
log = logging.getLogger(__name__)


def _build_sqlite_repo(config):
    repo = SqliteRepository(config.sqlite_path)
    repo.create_schema()
    repo.seed_defaults()
    return repo


@click.group()
def cli() -> None:
    pass


@cli.command("generate-template")
@click.option("--table", "table_name", required=True)
@click.option("--dept", "dept_code", required=True)
@click.option("--schema", "schema_name", required=False)
def generate_template(table_name: str, dept_code: str, schema_name: Optional[str]) -> None:
    config = load_config()
    repo = _build_sqlite_repo(config)
    from generator.db.connection import get_single_connection
    from generator.metadata.introspector import OracleIntrospector

    conn = get_single_connection(config)
    try:
        introspector = OracleIntrospector(conn)
        engine = TemplateEngine(config, repo, introspector)
        crud = engine.generate_crud_package(table_name, dept_code, schema_name=schema_name)
        trigger = engine.generate_trigger(table_name, dept_code, schema_name=schema_name)
        validation = engine.generate_validation_proc(table_name, dept_code, schema_name=schema_name)
        click.echo(f"CRUD: {crud}")
        click.echo(f"TRIGGER: {trigger}")
        click.echo(f"VALIDATION: {validation}")
    finally:
        conn.close()


@cli.command("generate-hybrid")
@click.option("--table", "table_name", required=True)
@click.option("--dept", "dept_code", required=True)
@click.option("--schema", "schema_name", required=False)
def generate_hybrid(table_name: str, dept_code: str, schema_name: Optional[str]) -> None:
    result = generation_service.generate_hybrid(table_name, dept_code, schema_name=schema_name)
    click.echo(f"HYBRID: {result.output_path}")
    click.echo(f"Status: {result.generation_status} | Rules applied: {result.rules_applied} | Failed: {result.failed_rules}")
    click.echo(f"Generation time: {result.generation_time_ms}ms")


@cli.command("generate-from-db")
@click.option("--schema", "schema_name", required=True, help="Oracle schema to introspect")
@click.option("--describe", "user_need", required=True,
              help="Plain-language description of the PL/SQL you need")
@click.option("--out", "out_path", required=False, type=click.Path(dir_okay=False, path_type=str),
              help="Optional file to write the generated PL/SQL to")
def generate_from_db(schema_name: str, user_need: str, out_path: Optional[str]) -> None:
    """Introspect a live Oracle schema and generate PL/SQL grounded in it."""
    from generator.services.db_introspect_service import build_default_service

    service = build_default_service()
    try:
        result = service.generate_plsql_for_need(schema_name, user_need)
    finally:
        # build_default_service opens a single connection; close it
        try:
            service._conn.close()  # noqa: SLF001 — service owns the connection
        except Exception:
            pass

    click.echo(f"Schema: {result.schema_name}")
    click.echo(f"Referenced tables: {', '.join(result.referenced_tables) or '(none)'}")
    if result.unknown_references:
        click.echo(
            "WARNING: LLM referenced identifiers not found in the schema: "
            + ", ".join(result.unknown_references)
        )
    if out_path:
        Path(out_path).write_text(result.plsql, encoding="utf-8")
        click.echo(f"Wrote PL/SQL to {out_path}")
    else:
        click.echo(result.plsql)


@cli.command("show-logs")
@click.option("--limit", default=10, show_default=True)
def show_logs(limit: int) -> None:
    config = load_config()
    repo = _build_sqlite_repo(config)
    for row in repo.get_recent_logs(limit=limit):
        click.echo(row)


@cli.command("generate-offline")
@click.option("--input", "input_path", required=False, type=click.Path(exists=True, dir_okay=False, path_type=str))
def generate_offline(input_path: Optional[str]) -> None:
    """Generate all SQL artifacts from JSON input or interactive prompts, with no Oracle required."""
    config = load_config()
    repo = _build_sqlite_repo(config)

    project = _load_project_from_user(repo, input_path)
    result = generation_service.generate_offline(project)

    click.echo(f"HYBRID: {result.output_path}")
    click.echo(f"Status: {result.generation_status} | Rules applied: {result.rules_applied} | Failed: {result.failed_rules}")
    click.echo(f"Generation time: {result.generation_time_ms}ms")


@cli.command("wizard")
def wizard() -> None:
    """Interactive setup for collecting business context, rules, and input source."""
    config = load_config()
    repo = _build_sqlite_repo(config)
    project = _load_project_from_user(repo, None)

    result = generation_service.generate_offline(project)

    click.echo(f"HYBRID: {result.output_path}")
    click.echo(f"Status: {result.generation_status} | Rules applied: {result.rules_applied} | Failed: {result.failed_rules}")
    click.echo(f"Generation time: {result.generation_time_ms}ms")


def _resolver_from_rule_related_tables(rule: BusinessRule, table_meta: TableMetadata) -> list[str]:
    """
    Kept here for the generate-template command which still uses it directly.
    generate-offline and wizard now delegate to generation_service which owns
    this resolver internally.
    """
    return rule.related_tables_list


def _load_project_from_user(repo, input_path: Optional[str]) -> OfflineProjectInput:
    config = load_config()
    click.echo("Business setup")
    business_name = click.prompt("What business are you generating code for?")
    business_context = click.prompt("Briefly describe the business process or system")
    business_rules_summary = click.prompt("What business rules should the generated code enforce?")

    # FIX: DB connectivity is now decided up-front, before any business/dept
    # config, so that later steps can decide whether to introspect a live
    # Oracle schema. Credentials are stored via os.environ so subsequent
    # load_config() calls pick them up — nothing is hardcoded and nothing is
    # written to disk unless the user explicitly saves the input spec.
    if click.confirm("Is there an Oracle database to connect to?", default=False):
        _prompt_oracle_connection()

    dept_code = click.prompt("What department code should own this generation?").upper()
    source = click.prompt(
        "Where are your inputs?",
        type=click.Choice(["file", "manual"], case_sensitive=False),
        default="file" if input_path else "manual",
        show_choices=True,
    ).lower()

    click.echo(f"Captured business: {business_name}")
    click.echo(f"Business context: {business_context}")
    click.echo(f"Business rules: {business_rules_summary}")

    if source == "file":
        resolved_path = input_path or click.prompt("Enter the JSON input file path", type=click.Path(exists=True, dir_okay=False, path_type=str))
        project = load_offline_input(resolved_path)
        click.echo(f"Loaded inputs from {resolved_path}")
        return project

    table_name = click.prompt("What table should be generated?").upper()
    schema_name = click.prompt("What schema owns the table?", default=dept_code)
    pk_column = click.prompt("What is the primary key column name?")
    pk_type = click.prompt("What is the primary key datatype?", default="NUMBER")
    column_count = click.prompt("How many columns should be defined?", type=int, default=1)
    columns = [_prompt_column(i + 1, pk_column if i == 0 else None) for i in range(column_count)]
    if not any(column.is_pk for column in columns):
        columns[0] = ColumnInfo(
            column_id=columns[0].column_id,
            column_name=pk_column.upper(),
            data_type=pk_type.split("(")[0].upper(),
            data_length=columns[0].data_length,
            data_precision=columns[0].data_precision,
            data_scale=columns[0].data_scale,
            nullable=False,
            is_pk=True,
            is_fk=False,
            has_default=False,
            char_used=columns[0].char_used,
        )

    table_meta = TableMetadata(
        schema_name=schema_name.upper(),
        table_name=table_name,
        pk_column=pk_column.upper(),
        pk_type=pk_type,
        columns=columns,
    )

    # FIX: previously table_id and dept_id were hardcoded to 1 in _prompt_rules
    # regardless of what the user actually selected here. Now resolved for
    # real against the control store: the department must already exist
    # (fail loudly and tell the user how to fix it, rather than silently
    # generating code scoped to the wrong department), and the table is
    # auto-registered if this is the first time it's being generated —
    # the user is, after all, literally defining it right now.
    dept = repo.get_dept(dept_code)
    if dept is None:
        raise click.ClickException(
            f"Department {dept_code!r} is not registered. "
            f"Known departments: {', '.join(d.dept_code for d in repo.list_depts()) or '(none)'}. "
            "Register it first, then re-run the wizard."
        )

    table_reg = repo.get_table_registration(table_name, dept_code)
    if table_reg is None:
        table_reg = repo.register_table(
            dept_code=dept_code,
            schema_name=schema_name.upper(),
            table_name=table_name,
            pk_column=pk_column.upper(),
            pk_data_type=pk_type,
        )
        click.echo(f"Registered {schema_name.upper()}.{table_name} under department {dept_code}.")

    structured_rules = _prompt_rules(dept, table_reg, table_name, "STRUCTURED")
    freeform_rules = _prompt_rules(dept, table_reg, table_name, "FREEFORM")

    save_spec = click.confirm("Save the captured input as JSON for reuse?", default=True)
    if save_spec:
        output_path = click.prompt(
            "Where should the JSON file be saved?",
            default=str(Path(config.output_dir) / f"{table_name.lower()}_input.json"),
            type=click.Path(dir_okay=False, path_type=str),
        )
        write_offline_input(output_path, OfflineProjectInput(table_meta, structured_rules, freeform_rules))
        click.echo(f"Saved input spec to {output_path}")

    return OfflineProjectInput(table_meta, structured_rules, freeform_rules)


def _prompt_oracle_connection(max_attempts: int = 3) -> None:
    """
    Collect Oracle connection details from the user and validate them.

    Credentials are stored ONLY in os.environ (process-local) so that
    load_config() can pick them up on subsequent calls. Nothing is written
    to disk. Password input is hidden. The connection is validated with a
    SELECT 1 FROM DUAL before we return; on failure the user is re-prompted.
    """
    import oracledb  # local import so tests can mock without touching module import

    for attempt in range(1, max_attempts + 1):
        host = click.prompt("Oracle host").strip()
        port = click.prompt("Oracle port", type=int, default=1521)
        service = click.prompt("Service name or SID").strip()
        api_key = click.prompt("Database username (API key)").strip()
        password = click.prompt("Database password (security credential)", hide_input=True)

        dsn = f"{host}:{port}/{service}"

        # Set env vars so load_config() (called elsewhere) picks these up.
        os.environ["ORACLE_DSN"] = dsn
        os.environ["ORACLE_USER"] = api_key
        os.environ["ORACLE_PASSWORD"] = password
        os.environ["ORACLE_TARGET_SCHEMA"] = api_key.upper()

        try:
            conn = oracledb.connect(user=api_key, password=password, dsn=dsn)
        except Exception as e:  # oracledb.Error and network errors
            click.echo(f"Connection failed: {e}")
            if attempt >= max_attempts:
                raise click.ClickException(
                    f"Could not connect to Oracle after {max_attempts} attempts."
                )
            if not click.confirm("Try again?", default=True):
                raise click.ClickException("Oracle connection aborted by user.")
            continue

        try:
            with conn.cursor() as cur:
                cur.execute("SELECT 1 FROM DUAL")
                cur.fetchone()
        finally:
            conn.close()

        click.echo(f"Connected to {dsn} as {api_key}.")
        return


def _prompt_column(index: int, pk_column_hint: Optional[str]) -> ColumnInfo:
    click.echo(f"Column {index}")
    column_name = click.prompt("  Name").upper()
    data_type = click.prompt("  Datatype (NUMBER, VARCHAR2, DATE, etc.)").upper()
    data_length = click.prompt("  Length", type=int, default=0)
    precision = click.prompt("  Precision", type=int, default=0)
    scale = click.prompt("  Scale", type=int, default=0)
    nullable = click.confirm("  Nullable?", default=True)
    is_pk = click.confirm("  Is this the primary key?", default=bool(pk_column_hint and pk_column_hint.upper() == column_name))
    is_fk = click.confirm("  Is this a foreign key?", default=False)
    has_default = click.confirm("  Has a default value?", default=False)
    char_used = click.prompt("  CHAR or BYTE semantics (or blank)", default="", show_default=False)
    return ColumnInfo(
        column_id=index,
        column_name=column_name,
        data_type=data_type,
        data_length=data_length or None,
        data_precision=precision or None,
        data_scale=scale or None,
        nullable=nullable,
        is_pk=is_pk,
        is_fk=is_fk,
        has_default=has_default,
        char_used=char_used.upper() or None,
    )


def _prompt_rules(dept, table_reg, table_name: str, rule_type: str) -> list[BusinessRule]:
    rules: list[BusinessRule] = []
    count = click.prompt(f"How many {rule_type.lower()} rules do you want to define?", type=int, default=0)
    for index in range(count):
        click.echo(f"{rule_type.title()} rule {index + 1}")
        rule_name = click.prompt("  Rule name")
        # FIX: previously, for FREEFORM rules, a second prompt
        # ("Freeform intent or plain-English rule") was asked here and its
        # answer was discarded — the click.prompt() call result was never
        # assigned to anything. That question had zero effect on generated
        # code. Rather than silently keep asking a dead question, this single
        # "Rule description" field is now the one and only place the
        # freeform intent is captured, and it's what actually gets sent to
        # Groq in llm/bridge.py's build_rule_prompt().
        description = click.prompt("  Rule description (plain English is fine for freeform rules)")
        error_message = click.prompt("  Error message to raise")
        rule_condition = None
        related_tables = None
        if rule_type == "STRUCTURED":
            rule_condition = click.prompt("  PL/SQL condition")
        else:
            # FIX: this is the genuinely new, previously-missing question.
            # Without it there was no way for a freeform rule to ever be
            # allowed to look up another table — the resolver had nothing
            # to resolve from. Blank input is fine (most rules are
            # single-table); the LLM bridge and Phase 4 validator both
            # already handle an empty allowed_tables list correctly.
            related_tables = click.prompt(
                "  Related tables this rule may look up, if any "
                "(comma-separated, e.g. JOBS,DEPARTMENTS — leave blank if none)",
                default="",
                show_default=False,
            ).strip() or None

        rules.append(
            BusinessRule(
                rule_id=index + 1,
                # FIX: was hardcoded to 1 regardless of the department/table
                # actually selected earlier in the wizard.
                table_id=table_reg.table_id,
                dept_id=dept.dept_id,
                table_name=table_name,
                dept_code=dept.dept_code,
                rule_name=rule_name,
                rule_type=rule_type,
                rule_description=description,
                rule_condition=rule_condition,
                error_message=error_message,
                priority=10 + index,
                related_tables=related_tables,
            )
        )
    return rules


if __name__ == "__main__":
    cli()