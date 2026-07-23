"""
generator/offline_input.py
Load offline generation input from JSON provided by the user.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Optional

from generator.models import BusinessRule, ColumnInfo, TableMetadata


@dataclass
class OfflineProjectInput:
    table_metadata: TableMetadata
    structured_rules: list[BusinessRule]
    freeform_rules: list[BusinessRule]


def load_offline_input(path: str | Path) -> OfflineProjectInput:
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    table_meta = _table_metadata_from_dict(raw["table_metadata"])
    structured_rules = [_business_rule_from_dict(item) for item in raw.get("structured_rules", [])]
    freeform_rules = [_business_rule_from_dict(item) for item in raw.get("freeform_rules", [])]
    return OfflineProjectInput(table_meta, structured_rules, freeform_rules)


def write_offline_input(path: str | Path, payload: OfflineProjectInput) -> None:
    data = {
        "table_metadata": _table_metadata_to_dict(payload.table_metadata),
        "structured_rules": [_business_rule_to_dict(rule) for rule in payload.structured_rules],
        "freeform_rules": [_business_rule_to_dict(rule) for rule in payload.freeform_rules],
    }
    Path(path).write_text(json.dumps(data, indent=2), encoding="utf-8")


def _table_metadata_from_dict(data: dict[str, Any]) -> TableMetadata:
    columns = [_column_from_dict(item) for item in data["columns"]]
    return TableMetadata(
        schema_name=data["schema_name"],
        table_name=data["table_name"],
        pk_column=data["pk_column"],
        pk_type=data["pk_type"],
        columns=columns,
    )


def _column_from_dict(data: dict[str, Any]) -> ColumnInfo:
    return ColumnInfo(
        column_id=data["column_id"],
        column_name=data["column_name"],
        data_type=data["data_type"],
        data_length=data.get("data_length"),
        data_precision=data.get("data_precision"),
        data_scale=data.get("data_scale"),
        nullable=data.get("nullable", True),
        is_pk=data.get("is_pk", False),
        is_fk=data.get("is_fk", False),
        has_default=data.get("has_default", False),
        char_used=data.get("char_used"),
    )


def _business_rule_from_dict(data: dict[str, Any]) -> BusinessRule:
    return BusinessRule(
        rule_id=data["rule_id"],
        table_id=data["table_id"],
        dept_id=data["dept_id"],
        table_name=data["table_name"],
        dept_code=data["dept_code"],
        rule_name=data["rule_name"],
        rule_type=data["rule_type"],
        rule_description=data["rule_description"],
        rule_condition=data.get("rule_condition"),
        error_message=data["error_message"],
        priority=data.get("priority", 100),
        rule_status=data.get("rule_status", "ACTIVE"),
        validated_fragment=data.get("validated_fragment"),
        is_active=data.get("is_active", True),
        # FIX: previously missing — meant JSON-supplied related_tables was
        # silently dropped on load even if someone hand-added it to the file.
        related_tables=data.get("related_tables"),
    )


def _table_metadata_to_dict(table_meta: TableMetadata) -> dict[str, Any]:
    return {
        "schema_name": table_meta.schema_name,
        "table_name": table_meta.table_name,
        "pk_column": table_meta.pk_column,
        "pk_type": table_meta.pk_type,
        "columns": [asdict(column) for column in table_meta.columns],
    }


def _business_rule_to_dict(rule: BusinessRule) -> dict[str, Any]:
    # asdict() picks up related_tables automatically since it's a dataclass
    # field — no change needed here beyond what models.py now defines.
    return asdict(rule)