"""A backup, a migration and the deletion of old data never run at the same time, and never two of
them (ADR 0016).

pg_dump holds a light lock on every table until its end. A migration that needs a heavy one would
wait for it, and everybody who uses the app would wait behind the migration. And a file that is
deleted while a backup is made looks as if it were lost.

The lock belongs to a connection to the database. When its program dies, it is gone.
"""

from collections.abc import Iterator
from contextlib import contextmanager, suppress

from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError

from app.common.exceptions import AppError

# Any number, as long as nobody else in this database uses it: "fops" in ASCII.
LOCK = 0x666F7073
# How long a migration waits for a lock on a table. Everybody else waits behind it.
LOCK_WAIT = "5s"
TAKE = f"SELECT pg_try_advisory_lock({LOCK})"
GIVE_BACK = f"SELECT pg_advisory_unlock({LOCK})"


class SomebodyElseError(AppError):
    default_code = "BACKUP_OR_MIGRATION_RUNS"
    default_message = (
        "A backup, a migration or a deletion of old data is running on this database. Try again"
        " in some minutes."
    )


@contextmanager
def alone(engine: Engine) -> Iterator[None]:
    """Raises ``SomebodyElseError``, and never waits."""
    connection = engine.connect().execution_options(isolation_level="AUTOCOMMIT")
    try:
        if not connection.scalar(text(TAKE)):
            raise SomebodyElseError()
        try:
            yield
        finally:
            # PostgreSQL ends a closed connection a moment later. Whoever comes directly after this
            # one would still find the lock taken. Without a connection there is no lock either.
            with suppress(DBAPIError):
                connection.scalar(text(GIVE_BACK))
    finally:
        # Really closed, and not given back to the pool: the lock belongs to the connection.
        if not connection.invalidated:
            connection.detach()
        connection.close()
