"""
generator/llm/bridge.py
Path B — Groq LLM Bridge.

Responsibilities:
- Call the Groq chat completions API (OpenAI-compatible endpoint) via httpx
- API key read from config — NEVER logged or printed, not even in debug mode
- Build a minimal, rule-specific prompt (no full schema dump)
- Extract fragment between --FRAGMENT_START-- / --FRAGMENT_END-- delimiters
- Retry on HTTP 5xx (transient server error)
- Backoff + retry once on HTTP 429 (rate limit) — free-tier aware
- Reject response entirely if delimiters are missing or malformed
- LLM is ONLY asked to produce a small PL/SQL fragment, never a full object
"""

from __future__ import annotations

import logging
import re
import time
from typing import List, Optional

import httpx

from generator.config import Config
from generator.models import BusinessRule, ColumnInfo

log = logging.getLogger(__name__)

# Delimiters the LLM is instructed to wrap its fragment in
_FRAG_START = "--FRAGMENT_START--"
_FRAG_END   = "--FRAGMENT_END--"

# Denylist phrases checked on the raw LLM response BEFORE delimiter extraction
# (belt-and-suspenders: Phase 4 also runs the fragment through a denylist)
_RESPONSE_DENYLIST = re.compile(
    r"\b(EXECUTE\s+IMMEDIATE|CREATE\s+(OR\s+REPLACE\s+)?(PACKAGE|PROCEDURE|TRIGGER|TABLE"
    r"|FUNCTION|TYPE|VIEW|SEQUENCE)|DROP\s+TABLE|GRANT\s+|REVOKE\s+)\b",
    re.IGNORECASE,
)

# System prompt that instructs the LLM on its role and output format
_SYSTEM_PROMPT = """\
You are a PL/SQL validation fragment generator. Your ONLY job is to produce a \
single small PL/SQL condition or IF-block fragment that implements a specific \
business rule.

STRICT OUTPUT FORMAT:
- Begin your output with exactly: --FRAGMENT_START--
- End your output with exactly:   --FRAGMENT_END--
- Between those delimiters, write ONLY the PL/SQL fragment.
- The fragment will be placed inside a standalone PL/SQL validation procedure \
that runs BEFORE INSERT OR UPDATE on a specific table.
- Use p_column_name parameter references (e.g. p_salary, p_job_id).

ABSOLUTE PROHIBITIONS — your output MUST NOT contain:
- Any DDL: CREATE, DROP, ALTER, TRUNCATE, GRANT, REVOKE
- EXECUTE IMMEDIATE or any dynamic SQL
- Any DBMS_* or UTL_* package calls
- Any reference to tables other than the one explicitly listed in the user message
- Any DML that modifies data: INSERT, UPDATE, DELETE, MERGE
  (SELECT for lookups on the specified related tables is allowed)
- COMMIT or ROLLBACK
- CREATE OR REPLACE of any object

REQUIRED:
- Use RAISE_APPLICATION_ERROR(-20001, '...') to signal a violation.
- Keep the fragment under 25 lines.
- Only reference columns explicitly listed in the "RELEVANT COLUMNS" section.
- Only reference tables explicitly listed as "ALLOWED LOOKUP TABLES".

If you cannot produce a safe, compliant fragment, output ONLY:
--FRAGMENT_START--
-- CANNOT_GENERATE: <one-line reason>
--FRAGMENT_END--
"""


class LLMBridge:
    """
    Groq API client for generating small PL/SQL validation fragments.
    API key is held in config and never logged.
    """

    def __init__(self, config: Config) -> None:
        self._config   = config
        self._endpoint = config.groq_endpoint
        self._model    = config.groq_model
        self._timeout  = config.groq_timeout_s
        self._max_retries = config.groq_max_retries
        # httpx client (re-used across calls in one generator session)
        self._client = httpx.Client(timeout=self._timeout)

    def close(self) -> None:
        self._client.close()

    # ── Public API ────────────────────────────────────────────────────────────

    def build_rule_prompt(
        self,
        rule:              BusinessRule,
        relevant_columns:  List[ColumnInfo],
        allowed_tables:    Optional[List[str]] = None,
    ) -> str:
        """
        Build a minimal, rule-specific prompt.
        Sends ONLY the columns relevant to this rule, not the full schema.
        allowed_tables: any related tables the LLM is permitted to SELECT from.
        """
        col_block = "\n".join(
            f"  - {c.column_name} ({c.plsql_type})"
            f"{'  [NOT NULL]' if not c.nullable else ''}"
            f"{'  [PK]' if c.is_pk else ''}"
            f"{'  [FK]' if c.is_fk else ''}"
            for c in relevant_columns
        )

        tables_block = ""
        if allowed_tables:
            tables_block = (
                "\n\nALLOWED LOOKUP TABLES (SELECT only, no DML):\n"
                + "\n".join(f"  - {t}" for t in allowed_tables)
            )

        return (
            f"TARGET TABLE: {rule.table_name}\n"
            f"PROCEDURE PARAMETER STYLE: p_column_name (e.g. p_salary for SALARY column)\n\n"
            f"RELEVANT COLUMNS (only these exist in your context):\n{col_block}"
            f"{tables_block}\n\n"
            f"BUSINESS RULE TO IMPLEMENT:\n"
            f"  Rule: {rule.rule_name}\n"
            f"  Description: {rule.rule_description}\n"
            f"  Error message to raise on violation: '{rule.error_message}'\n\n"
            f"Generate the PL/SQL fragment now. "
            f"Remember to wrap your output between {_FRAG_START} and {_FRAG_END}."
        )

    def call_llm(self, prompt: str, context_label: str = "") -> str:
        """
        Send prompt to Groq, return the extracted fragment string.
        Raises RuntimeError if extraction fails after retries.
        API key is never logged — only the label/model are logged.
        """
        log.info("LLM call: model=%s label=%r", self._model, context_label)

        headers = {
            "Authorization": f"Bearer {self._config.groq_api_key}",  # key not logged
            "Content-Type":  "application/json",
        }
        payload = {
            "model": self._model,
            "messages": [
                {"role": "system", "content": _SYSTEM_PROMPT},
                {"role": "user",   "content": prompt},
            ],
            "temperature":  0.1,    # Low temperature → more deterministic/predictable
            "max_tokens":   512,    # Fragments should be short
        }

        last_error: Optional[Exception] = None
        backoff = 5.0  # seconds

        for attempt in range(1, self._max_retries + 1):
            try:
                resp = self._client.post(
                    self._endpoint,
                    headers=headers,
                    json=payload,
                )

                # ── Handle rate limit (429) ──────────────────────────────────
                if resp.status_code == 429:
                    retry_after = float(resp.headers.get("Retry-After", backoff))
                    log.warning(
                        "Groq rate limit (429). Backing off %.1fs before retry %d/%d.",
                        retry_after, attempt, self._max_retries,
                    )
                    time.sleep(retry_after)
                    backoff *= 2  # Exponential backoff for subsequent 429s
                    continue

                # ── Handle transient server errors (5xx) ─────────────────────
                if resp.status_code >= 500:
                    log.warning(
                        "Groq server error %d (attempt %d/%d). Retrying in %.1fs.",
                        resp.status_code, attempt, self._max_retries, backoff,
                    )
                    time.sleep(backoff)
                    backoff *= 2
                    continue

                resp.raise_for_status()  # 4xx (other than 429) → raise immediately

                raw_content = resp.json()["choices"][0]["message"]["content"]
                log.debug("LLM raw response length: %d chars", len(raw_content))

                fragment = self._extract_fragment(raw_content)
                return fragment

            except httpx.TimeoutException as e:
                last_error = e
                log.warning(
                    "Groq request timeout (attempt %d/%d). Retrying in %.1fs.",
                    attempt, self._max_retries, backoff,
                )
                time.sleep(backoff)
                backoff *= 2

            except (httpx.HTTPStatusError, httpx.RequestError) as e:
                last_error = e
                log.error("Groq HTTP error (attempt %d): %s", attempt, e)
                break  # Non-retriable

        raise RuntimeError(
            f"LLM call failed after {self._max_retries} attempts. "
            f"Last error: {last_error}"
        )

    def call_llm_with_fixup(
        self,
        original_prompt: str,
        compile_error:   str,
        context_label:   str = "",
    ) -> str:
        """
        Second attempt: feed the compile error back to the LLM and ask for a fix.
        Called by Phase 4 validator on the first validation failure.
        """
        fixup_prompt = (
            f"{original_prompt}\n\n"
            f"IMPORTANT — YOUR PREVIOUS ATTEMPT FAILED VALIDATION.\n"
            f"Compile/syntax error received:\n{compile_error}\n\n"
            f"Please fix the fragment so it is syntactically valid PL/SQL. "
            f"Ensure it still conforms to all ABSOLUTE PROHIBITIONS above.\n"
            f"Output ONLY between {_FRAG_START} and {_FRAG_END}."
        )
        log.info("LLM fixup call for %r", context_label)
        return self.call_llm(fixup_prompt, context_label=f"{context_label}[RETRY]")

    # ── Private helpers ───────────────────────────────────────────────────────

    def _extract_fragment(self, raw: str) -> str:
        """
        Extract content between --FRAGMENT_START-- and --FRAGMENT_END--.
        Raises ValueError if delimiters are missing, malformed, or content is empty.
        """
        start_idx = raw.find(_FRAG_START)
        end_idx   = raw.find(_FRAG_END)

        if start_idx == -1:
            raise ValueError(
                f"LLM response missing {_FRAG_START!r} delimiter. "
                f"Raw response (first 300 chars): {raw[:300]!r}"
            )
        if end_idx == -1:
            raise ValueError(
                f"LLM response missing {_FRAG_END!r} delimiter. "
                f"Raw response (first 300 chars): {raw[:300]!r}"
            )
        if end_idx <= start_idx:
            raise ValueError(
                f"{_FRAG_END!r} appears before {_FRAG_START!r} in LLM response."
            )

        fragment = raw[start_idx + len(_FRAG_START):end_idx].strip()

        if not fragment:
            raise ValueError("LLM returned empty fragment between delimiters.")

        # Check for CANNOT_GENERATE signal
        if fragment.startswith("-- CANNOT_GENERATE"):
            reason = fragment.replace("-- CANNOT_GENERATE:", "").strip()
            raise ValueError(f"LLM signalled it cannot generate a safe fragment: {reason}")

        # Belt-and-suspenders: check raw LLM response for obviously prohibited content
        # before returning. Phase 4 runs a full denylist pass independently.
        match = _RESPONSE_DENYLIST.search(fragment)
        if match:
            raise ValueError(
                f"LLM fragment contains prohibited keyword {match.group()!r}. "
                "Rejecting before validation."
            )

        return fragment
