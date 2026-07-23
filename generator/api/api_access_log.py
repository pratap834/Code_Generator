"""
generator/api/api_access_log.py
Structured API access logger — writes JSONL to output/api_access.log.

This is DISTINCT from GeneratedCodeLog (which tracks generation outcomes).
This log tracks every API request for auditing purposes:
  - request_id is the join key across this log, the generation log, and the
    GenerationResponse body
  - The actual API key is NEVER written here — only a masked identifier
    (e.g. the first 4 + last 4 chars with stars in between) so the log
    is safe to share for debugging without exposing credentials.
"""

from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

log = logging.getLogger(__name__)


def _mask_key(key: str) -> str:
    """Return a masked version of an API key, safe for logging."""
    if not key:
        return "(empty)"
    if len(key) <= 8:
        return "****"
    return f"{key[:4]}{'*' * (len(key) - 8)}{key[-4:]}"


class APIAccessLogger:
    """
    Writes one JSONL line per API request to output/api_access.log.

    Fields per line:
      request_id, endpoint, api_key_id (masked), timestamp_utc,
      status_code, duration_ms, success
    """

    def __init__(self, output_dir: Path) -> None:
        self._path = Path(output_dir) / "api_access.log"
        self._path.parent.mkdir(parents=True, exist_ok=True)

    def log_request(
        self,
        *,
        request_id: str,
        endpoint: str,
        api_key: str,
        timestamp_utc: datetime,
        status_code: int,
        duration_ms: int,
        success: bool,
    ) -> None:
        record = {
            "request_id": request_id,
            "endpoint": endpoint,
            "api_key_id": _mask_key(api_key),
            "timestamp_utc": timestamp_utc.isoformat(),
            "status_code": status_code,
            "duration_ms": duration_ms,
            "success": success,
        }
        try:
            with self._path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(record, ensure_ascii=True))
                fh.write("\n")
        except OSError as exc:
            log.warning("Failed to write API access log entry: %s", exc)


# Module-level singleton — initialised lazily on first use so tests can
# override output_dir without touching the real filesystem.
_logger_instance: Optional[APIAccessLogger] = None


def get_access_logger() -> APIAccessLogger:
    global _logger_instance
    if _logger_instance is None:
        from generator.config import load_config
        config = load_config()
        _logger_instance = APIAccessLogger(config.output_dir)
    return _logger_instance
