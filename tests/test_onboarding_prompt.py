"""
Tests for the Oracle onboarding prompt in generator.cli.

We invoke the Click command via CliRunner and mock oracledb.connect so no
live database is touched.
"""

from __future__ import annotations

import os
from unittest.mock import MagicMock, patch

import pytest
from click.testing import CliRunner

from generator.cli import _prompt_oracle_connection


@pytest.fixture(autouse=True)
def _clear_env(monkeypatch):
    for k in ("ORACLE_DSN", "ORACLE_USER", "ORACLE_PASSWORD", "ORACLE_TARGET_SCHEMA"):
        monkeypatch.delenv(k, raising=False)
    yield


def _fake_connect_ok():
    """Return a fake oracledb.connect that yields a connection with a working cursor."""
    cur = MagicMock()
    cur.__enter__ = lambda s: cur
    cur.__exit__ = lambda *a: False
    cur.fetchone.return_value = (1,)
    conn = MagicMock()
    conn.cursor.return_value = cur
    return MagicMock(return_value=conn)


def test_prompt_oracle_connection_sets_env_on_success():
    fake_connect = _fake_connect_ok()

    # Feed answers to click prompts: host, port, service, user, password.
    inputs = "orahost\n1521\nORCLPDB\nhr_user\nhr_pw\n"

    runner = CliRunner()
    with patch("oracledb.connect", fake_connect):
        # _prompt_oracle_connection uses click.prompt/confirm, which read from stdin.
        # CliRunner.isolation() provides a fake stdin fed by `input=`.
        with runner.isolation(input=inputs):
            _prompt_oracle_connection()

    assert os.environ["ORACLE_DSN"] == "orahost:1521/ORCLPDB"
    assert os.environ["ORACLE_USER"] == "hr_user"
    assert os.environ["ORACLE_PASSWORD"] == "hr_pw"
    assert os.environ["ORACLE_TARGET_SCHEMA"] == "HR_USER"

    # Validated with SELECT 1 FROM DUAL.
    conn = fake_connect.return_value
    cur = conn.cursor.return_value
    cur.execute.assert_called_once()
    executed_sql = cur.execute.call_args[0][0]
    assert "DUAL" in executed_sql.upper()
    conn.close.assert_called_once()


def test_prompt_oracle_connection_fails_after_max_attempts():
    # Simulate every connect attempt raising.
    fake_connect = MagicMock(side_effect=RuntimeError("ORA-12154: TNS not resolved"))

    # Two full attempts, both fail; user declines to retry after the first.
    # After 2 failures (max_attempts=2) the ClickException is raised.
    inputs = (
        "orahost\n1521\nBAD\nu\np\n"   # first attempt inputs
        "y\n"                            # retry? yes
        "orahost\n1521\nBAD\nu\np\n"   # second attempt inputs
    )

    from click.exceptions import ClickException
    runner = CliRunner()
    with patch("oracledb.connect", fake_connect):
        with runner.isolation(input=inputs):
            with pytest.raises(ClickException):
                _prompt_oracle_connection(max_attempts=2)

    assert fake_connect.call_count == 2
