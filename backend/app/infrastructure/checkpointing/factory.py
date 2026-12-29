"""LangGraph's checkpointer in the ``langgraph`` schema (Doc 06 §8, ADR 0002).

The saver writes table names without a schema, so the schema comes from ``search_path`` on its
own connections. These are not SQLAlchemy's: the saver needs autocommit, dict rows, and no
prepared statements. A broken connection is checked and dropped before it is handed out, so
the pool recovers by itself after the database was away.

``setup_checkpointer`` creates the saver's tables. It is a step of the deploy, after
``alembic upgrade``, and never runs when the app starts.
"""

import os
import threading

import psycopg
from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from psycopg import sql
from psycopg.conninfo import make_conninfo
from psycopg.rows import DictRow, dict_row
from psycopg_pool import ConnectionPool
from sqlalchemy.engine import make_url

from app.config import Settings
from app.infrastructure.database.limited import MARGIN_S, LimitedConnection

CHECKPOINT_SCHEMA = "langgraph"


def checkpoint_conninfo(settings: Settings) -> str:
    """The same database as the app, in the form that psycopg reads."""
    url = make_url(settings.database_url.get_secret_value())
    # In single parts, and not as an address: there, a space in the password is an error.
    return make_conninfo(
        host=url.host,
        port=url.port,
        user=url.username,
        password=None if url.password is None else str(url.password),
        dbname=url.database,
    )


def _serializer() -> JsonPlusSerializer:
    """Only this type of ours is in a checkpoint. LangGraph reads it with a warning when it is not
    named, and says that a later version will refuse it. Then no waiting run could go on."""
    return JsonPlusSerializer(allowed_msgpack_modules=[("app.workflows.executor", "Waiting")])


def _options(settings: Settings) -> str:
    return (
        f"-c search_path={CHECKPOINT_SCHEMA}"
        f" -c statement_timeout={settings.db_statement_timeout_ms} -c timezone=UTC"
    )


_NOT_VALID = """
    SELECT c.relname FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid
    WHERE NOT i.indisvalid AND c.relnamespace = %s::regnamespace
"""


def _repair_indexes(connection: psycopg.Connection[DictRow]) -> None:
    """An index that was being built when the connection broke off stays, and is not valid. The
    saver sees one with its name, and goes on. And pg_dump leaves it out, so after a restore there
    is none."""
    for row in connection.execute(_NOT_VALID, (CHECKPOINT_SCHEMA,)).fetchall():
        name = sql.Identifier(CHECKPOINT_SCHEMA, row["relname"])
        connection.execute(sql.SQL("DROP INDEX CONCURRENTLY IF EXISTS {}").format(name))
    for step in PostgresSaver.MIGRATIONS:
        if step.strip().startswith("CREATE INDEX CONCURRENTLY IF NOT EXISTS"):
            connection.execute(step)


def setup_checkpointer(settings: Settings) -> None:
    """Creates or updates the saver's tables, and repairs what broke off. Doing it again changes
    nothing."""
    with psycopg.connect(
        checkpoint_conninfo(settings),
        autocommit=True,
        prepare_threshold=0,
        row_factory=dict_row,
        connect_timeout=settings.db_connect_timeout_s,
        # Its indexes are made concurrently, which can take longer than a normal statement.
        options=f"-c search_path={CHECKPOINT_SCHEMA} -c timezone=UTC",
        application_name="fieldops-setup-checkpointer",
    ) as connection:
        PostgresSaver(connection).setup()
        _repair_indexes(connection)


class Checkpoints:
    """One pool and one saver for each process.

    A Celery worker forks its children after it has imported the app, and a connection must
    never be shared between two processes. So the pool is made on first use, in the process that
    uses it.
    """

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._lock = threading.Lock()
        self._pid: int | None = None
        self._pool: ConnectionPool[psycopg.Connection[DictRow]] | None = None
        self._saver: PostgresSaver | None = None

    def saver(self) -> PostgresSaver:
        with self._lock:
            if self._saver is None or self._pid != os.getpid():
                self._pool = ConnectionPool(
                    checkpoint_conninfo(self._settings),
                    connection_class=LimitedConnection[DictRow],
                    configure=self._limit,
                    min_size=1,
                    max_size=self._settings.checkpoint_pool_size,
                    kwargs={
                        "autocommit": True,
                        "prepare_threshold": 0,
                        "row_factory": dict_row,
                        "connect_timeout": self._settings.db_connect_timeout_s,
                        "options": _options(self._settings),
                        "application_name": "fieldops-checkpoints",
                    },
                    check=ConnectionPool.check_connection,
                    timeout=self._settings.db_connect_timeout_s,
                    open=True,
                )
                self._saver = PostgresSaver(self._pool, serde=_serializer())
                self._pid = os.getpid()
            return self._saver

    def _limit(self, connection: psycopg.Connection[DictRow]) -> None:
        if isinstance(connection, LimitedConnection):
            connection.answer_within_s = self._settings.db_statement_timeout_ms / 1000 + MARGIN_S

    def close(self) -> None:
        with self._lock:
            if self._pool is not None and self._pid == os.getpid():
                self._pool.close()
            self._pool = None
            self._saver = None
