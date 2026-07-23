"""
generator/db/connection.py
Oracle connection management for the PL/SQL Code Generator.

Uses python-oracledb in Thin mode (no Oracle Client installation needed).
Provides a context manager for connections and a simple connection pool
for the tool's single-user CLI workload.

IMPORTANT: Credentials come from Config, never hardcoded here.
"""

from __future__ import annotations

import logging
from contextlib import contextmanager
from typing import Generator, Optional

import oracledb  # python-oracledb

from generator.config import Config

log = logging.getLogger(__name__)


class OracleConnectionPool:
    """
    Thin-mode Oracle connection pool.
    Scope: one pool per generator run (CLI session).
    Connection string, user, and password read from Config.
    Password is never logged.
    """

    def __init__(self, config: Config, min_size: int = 1, max_size: int = 5) -> None:
        self._config   = config
        self._min_size = min_size
        self._max_size = max_size
        self._pool: Optional[oracledb.ConnectionPool] = None

    def init(self) -> None:
        """Create the underlying connection pool. Call once at startup."""
        if self._pool is not None:
            return

        log.info(
            "Initialising Oracle pool: dsn=%s, user=%s",
            self._config.oracle_dsn,
            self._config.oracle_user,
        )
        # Thin mode is the default in python-oracledb 2.x; no client libs needed.
        self._pool = oracledb.create_pool(
            user     = self._config.oracle_user,
            password = self._config.oracle_password,   # not logged
            dsn      = self._config.oracle_dsn,
            min      = self._min_size,
            max      = self._max_size,
            increment= 1,
        )
        log.info("Oracle pool ready (min=%d, max=%d)", self._min_size, self._max_size)

    def close(self) -> None:
        """Close all pooled connections."""
        if self._pool:
            self._pool.close()
            self._pool = None
            log.info("Oracle pool closed.")

    @contextmanager
    def acquire(self) -> Generator[oracledb.Connection, None, None]:
        """Acquire a connection from the pool, auto-return on exit."""
        if self._pool is None:
            self.init()
        conn = self._pool.acquire()  # type: ignore[union-attr]
        try:
            yield conn
        finally:
            self._pool.release(conn)  # type: ignore[union-attr]

    def __enter__(self) -> "OracleConnectionPool":
        self.init()
        return self

    def __exit__(self, *_: object) -> None:
        self.close()


def get_single_connection(config: Config) -> oracledb.Connection:
    """
    Convenience: return a single (non-pooled) Oracle connection.
    Caller is responsible for closing it.
    Used in tests and one-shot scripts.
    """
    log.debug("Opening single Oracle connection: dsn=%s user=%s",
              config.oracle_dsn, config.oracle_user)
    return oracledb.connect(
        user     = config.oracle_user,
        password = config.oracle_password,
        dsn      = config.oracle_dsn,
    )
