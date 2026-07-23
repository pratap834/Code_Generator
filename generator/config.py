"""
generator/config.py
Configuration management for the PL/SQL Code Generator.

Reads from .env file and environment variables.
Handles the non-standard .env key format (e.g. 'groq API=...') used in this project.
Secrets (Groq API key, DB password) are NEVER logged or printed.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional


# ─── Path helpers ────────────────────────────────────────────────────────────

# Root of NORMAL_ONLY directory (where .env lives)
_ROOT_DIR = Path(__file__).parent.parent.resolve()
ENV_FILE   = _ROOT_DIR / ".env"

_QUOTE_CHARS = "\"'“”‘’"


# ─── Custom .env parser ───────────────────────────────────────────────────────

def _parse_env_file(env_path: Path) -> dict[str, str]:
    """
    Parse a .env file, tolerating non-standard key names (spaces, mixed case).
    Strips surrounding quotes from values.
    Returns a dict of {raw_key: value}.
    """
    result: dict[str, str] = {}
    if not env_path.exists():
        return result

    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        eq_pos = line.find("=")
        if eq_pos < 0:
            continue
        key   = line[:eq_pos].strip()
        value = line[eq_pos + 1:].strip()
        value = _strip_surrounding_quotes(value)
        result[key] = value

    return result


def _find_value(
    env_vars: dict[str, str],
    standard_name: str,
    *,
    fuzzy_pattern: Optional[str] = None,
    default: str = "",
) -> str:
    """
    Look up a config value in this priority order:
    1. OS environment variable (standard_name)
    2. .env entry matching standard_name exactly
    3. .env entry matching fuzzy_pattern (regex on normalized key)
    4. default
    """
    # 1. OS env takes highest priority (allows CI override)
    if standard_name in os.environ:
        return os.environ[standard_name]

    # 2. Exact key in .env
    if standard_name in env_vars:
        return env_vars[standard_name]

    # 3. Fuzzy match on normalized key (e.g. 'groq API' → 'GROQ_API')
    if fuzzy_pattern:
        pattern = re.compile(fuzzy_pattern, re.IGNORECASE)
        for raw_key, value in env_vars.items():
            normalized = re.sub(r"[^A-Z0-9]", "_", raw_key.upper())
            if pattern.search(normalized):
                return value

    return default


def _strip_surrounding_quotes(value: str) -> str:
    """Remove surrounding straight or curly quotes from .env values."""
    if len(value) < 2:
        return value

    while len(value) >= 2 and value[0] in _QUOTE_CHARS and value[-1] in _QUOTE_CHARS:
        value = value[1:-1].strip()
    return value


# ─── Config dataclass ─────────────────────────────────────────────────────────

@dataclass
class Config:
    # ── Oracle target DB (schema owning business tables, e.g. HR) ──
    oracle_dsn: str               # e.g. localhost:1521/XEPDB1
    oracle_user: str              # e.g. HR (or a read-only user on HR)
    oracle_password: str          # Never logged
    oracle_target_schema: str     # Schema that owns the tables (e.g. HR)

    # ── Control store ─────────────────────────────────────────────
    # 'sqlite'  → all control tables in a local SQLite file (default, no Oracle needed)
    # 'oracle'  → control tables in the same Oracle DB as target
    control_db_type: str = "sqlite"
    sqlite_path: Path = field(default_factory=lambda: _ROOT_DIR / "generator_control.db")

    # ── Groq / LLM ────────────────────────────────────────────────
    groq_api_key: str = ""        # Never logged
    groq_model: str   = "llama-3.3-70b-versatile"   # Current recommended (2026)
    groq_endpoint: str = "https://api.groq.com/openai/v1/chat/completions"
    groq_timeout_s: int = 30
    groq_max_retries: int = 3

    # ── Output ────────────────────────────────────────────────────
    output_dir: Path = field(default_factory=lambda: _ROOT_DIR / "output")

    # ── Generator identity ─────────────────────────────────────────
    # Schema that OWNS the generator control tables when control_db_type='oracle'.
    # Kept separate from oracle_target_schema so a bug in the generator
    # cannot directly corrupt application business data.
    control_oracle_schema: str = ""

    # ── Safety ────────────────────────────────────────────────────
    # Max Oracle identifier length to emit (19c supports 128 bytes,
    # but we stay defensive at 30 for broader compatibility unless overridden)
    max_identifier_len: int = 30

    def __post_init__(self) -> None:
        self.output_dir = Path(self.output_dir)
        self.sqlite_path = Path(self.sqlite_path)
        self.output_dir.mkdir(parents=True, exist_ok=True)

    # ── Redacted repr so secrets never appear in logs ──────────────
    def __repr__(self) -> str:
        return (
            f"Config(oracle_dsn={self.oracle_dsn!r}, "
            f"oracle_user={self.oracle_user!r}, "
            f"oracle_target_schema={self.oracle_target_schema!r}, "
            f"control_db_type={self.control_db_type!r}, "
            f"groq_model={self.groq_model!r}, "
            f"output_dir={self.output_dir})"
        )


# ─── Factory function ─────────────────────────────────────────────────────────

def load_config(env_file: Optional[Path] = None) -> Config:
    """
    Load configuration from .env file + OS environment variables.
    OS env vars override .env values.
    The Groq API key is read but never echoed or logged.
    """
    env_path = env_file or ENV_FILE
    env_vars = _parse_env_file(env_path)

    def get(standard: str, fuzzy: Optional[str] = None, default: str = "") -> str:
        return _find_value(env_vars, standard, fuzzy_pattern=fuzzy, default=default)

    return Config(
        # Oracle
        oracle_dsn             = get("ORACLE_DSN",             default="localhost:1521/XEPDB1"),
        oracle_user            = get("ORACLE_USER",            default="hr"),
        oracle_password        = get("ORACLE_PASSWORD",        default=""),
        oracle_target_schema   = get("ORACLE_TARGET_SCHEMA",   default="HR"),
        control_oracle_schema  = get("CONTROL_ORACLE_SCHEMA",  default=""),

        # Control store
        control_db_type = get("CONTROL_DB_TYPE", default="sqlite"),
        sqlite_path     = Path(get("SQLITE_PATH",
                                   default=str(_ROOT_DIR / "generator_control.db"))),

        # Groq — fuzzy pattern covers 'groq API', 'GROQ_API_KEY', 'GROQ_API' etc.
        groq_api_key   = get("GROQ_API_KEY", fuzzy=r"GROQ.*API", default=""),
        groq_model     = get("GROQ_MODEL",   default="llama-3.3-70b-versatile"),
        groq_endpoint  = get("GROQ_ENDPOINT",
                              default="https://api.groq.com/openai/v1/chat/completions"),
        groq_timeout_s  = int(get("GROQ_TIMEOUT_S",  default="30")),
        groq_max_retries = int(get("GROQ_MAX_RETRIES", default="3")),

        # Output
        output_dir = Path(get("OUTPUT_DIR", default=str(_ROOT_DIR / "output"))),

        # Safety
        max_identifier_len = int(get("MAX_IDENTIFIER_LEN", default="30")),
    )
