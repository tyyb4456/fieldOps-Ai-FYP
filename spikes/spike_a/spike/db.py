"""Connection pools. One for the domain, one for the checkpointer (separate so tests can cut one)."""

from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from spike import settings

_domain_pool: ConnectionPool | None = None
_ckpt_pool: ConnectionPool | None = None
_pid: int | None = None


def _reset_if_forked() -> None:
    global _domain_pool, _ckpt_pool, _pid
    if _pid != os.getpid():
        _domain_pool = None
        _ckpt_pool = None
        _pid = os.getpid()


def domain_pool() -> ConnectionPool:
    global _domain_pool
    _reset_if_forked()
    if _domain_pool is None:
        _domain_pool = ConnectionPool(
            settings.DOMAIN_DSN,
            min_size=1,
            max_size=8,
            kwargs={"row_factory": dict_row, "options": "-c search_path=app"},
            check=ConnectionPool.check_connection,
            open=True,
        )
    return _domain_pool


def checkpoint_pool() -> ConnectionPool:
    """Pool shaped the way PostgresSaver needs it (autocommit, no prepared statements, dict rows).

    The saver uses unqualified table names, so the dedicated schema comes from search_path.
    """
    global _ckpt_pool
    _reset_if_forked()
    if _ckpt_pool is None:
        _ckpt_pool = ConnectionPool(
            settings.CHECKPOINT_DSN,
            min_size=1,
            max_size=8,
            kwargs={
                "autocommit": True,
                "prepare_threshold": 0,
                "row_factory": dict_row,
                "options": f"-c search_path={settings.CHECKPOINT_SCHEMA}",
            },
            # Broken connections (after an outage) are discarded instead of handed out.
            check=ConnectionPool.check_connection,
            timeout=5,
            open=True,
        )
    return _ckpt_pool


@contextmanager
def tx() -> Iterator[psycopg.Connection]:
    """One short domain transaction."""
    with domain_pool().connection() as conn, conn.transaction():
        yield conn


def close_pools() -> None:
    global _domain_pool, _ckpt_pool
    for p in (_domain_pool, _ckpt_pool):
        if p is not None:
            p.close()
    _domain_pool = None
    _ckpt_pool = None
