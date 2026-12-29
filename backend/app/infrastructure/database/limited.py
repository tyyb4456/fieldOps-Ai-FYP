"""A connection that does not wait without an end (ADR 0016).

PostgreSQL stops a statement that takes too long. That is of no use when PostgreSQL itself, its disk
or the way to it stands still: then psycopg waits for ever, and with it a thread of the app, until
there is none left. So the app stops waiting a little after PostgreSQL should have done it, and
throws the connection away.
"""

from typing import Any, override

import psycopg
from psycopg import errors
from psycopg.abc import PQGen
from sqlalchemy import Engine, event, text
from sqlalchemy.orm import Session

# So much longer than a statement may take. PostgreSQL should be the one that stops it.
MARGIN_S = 5.0


class LimitedConnection[RowT](psycopg.Connection[RowT]):
    # Of one answer, not of a transaction. None: no limit.
    answer_within_s: float | None = None

    @override
    def wait[ResultT](
        self, gen: PQGen[ResultT], interval: float = 0.1, timeout: float | None = None
    ) -> ResultT:
        limit = self.answer_within_s if timeout is None else timeout
        try:
            return super().wait(gen, interval=interval, timeout=limit)
        except errors._WaitTimeout as error:
            if timeout is not None:
                raise
            # Nobody knows what it still does, so nobody may use it again.
            self.pgconn.finish()
            raise psycopg.OperationalError("the database did not answer in time") from error


def limit_answers(engine: Engine, *, statement_ms: int) -> None:
    seconds = statement_ms / 1000 + MARGIN_S

    def connect(_: Any, __: Any, arguments: Any, named: Any) -> LimitedConnection[Any]:
        connection = LimitedConnection.connect(*arguments, **named)
        connection.answer_within_s = seconds
        return connection

    def give_back(connection: LimitedConnection[Any] | None, _: Any) -> None:
        if connection is not None:
            connection.answer_within_s = seconds

    event.listen(engine, "do_connect", connect)
    event.listen(engine, "checkin", give_back)


def allow_longer(session: Session, *, seconds: int) -> None:
    """For this transaction. The normal limit is for people who wait for a page."""
    session.execute(text(f"SET LOCAL statement_timeout = '{seconds}s'"))
    connection = session.connection().connection.driver_connection
    if isinstance(connection, LimitedConnection):
        connection.answer_within_s = seconds + MARGIN_S
