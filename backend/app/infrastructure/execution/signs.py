"""Signs of life of the background work, in the database (ADR 0016).

In the database and not in Redis, so that a Redis that is away does not make everything look dead.
Whoever is at work writes its row again. Who stopped, also without an error, gets old there.
"""

import logging
import threading
import time
from collections.abc import Callable, Collection
from datetime import datetime

from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, sessionmaker

from app.common.types import TaskFailureStatus
from app.infrastructure.database.models import BackgroundSign, TaskFailure
from app.infrastructure.observability.outages import Outage

logger = logging.getLogger(__name__)

DISPATCHER = "dispatcher"
BEAT = "beat"
SCANNER = "scanner"
# How old the data in the newest good backup is, and not when it was made (ADR 0016).
BACKUP = "backup"
# The last try that did not work, with its reason. Gone after a good one.
BACKUP_FAILED = "backup:failed"
# When a backup was really restored, as a test.
BACKUP_TRIED = "backup:tried"
# How many files the database expects and nobody can open.
LOST_FILES = "files"
EVERY_S = 15.0


def queue_sign(queue: str) -> str:
    return f"queue:{queue}"


def job_sign(task_name: str) -> str:
    return f"job:{task_name}"


def _write(
    session: Session, name: str, value: int | None = None, at: datetime | None = None
) -> None:
    seen_at = func.now() if at is None else at
    statement = insert(BackgroundSign).values(name=name, value=value, seen_at=seen_at)
    session.execute(
        statement.on_conflict_do_update(
            index_elements=[BackgroundSign.name], set_={"seen_at": seen_at, "value": value}
        )
    )


class Signs:
    """Of one process. Nothing here ever raises: a sign is never a reason to stop working."""

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        *,
        every_s: float = EVERY_S,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._session_factory = session_factory
        self._every_s = every_s
        self._clock = clock
        self._lock = threading.Lock()
        self._last: dict[str, float] = {}
        self._outage = Outage(
            logger, "signs of life cannot be saved", "signs of life are saved again"
        )

    def give(self, name: str, value: int | None = None) -> None:
        """At most every 15 seconds. A try that did not work counts too, so a database that is
        away does not slow anybody down."""
        with self._lock:
            now = self._clock()
            last = self._last.get(name)
            if last is not None and now - last < self._every_s:
                return
            self._last[name] = now
        self._save(lambda session: _write(session, name, value))

    def set(self, name: str, *, value: int | None = None, at: datetime | None = None) -> None:
        """Always, and also for another time than now."""
        self._save(lambda session: _write(session, name, value, at))

    def remove(self, name: str) -> None:
        self._save(
            lambda session: session.execute(
                delete(BackgroundSign).where(BackgroundSign.name == name)
            )
        )

    def good_run(self, task_name: str) -> None:
        """Of a regular job. What failed before it is over: each run does all that is left."""

        def save(session: Session) -> None:
            _write(session, job_sign(task_name))
            session.execute(
                update(TaskFailure)
                .where(
                    TaskFailure.status == TaskFailureStatus.OPEN,
                    TaskFailure.task_name == task_name,
                )
                .values(status=TaskFailureStatus.RESOLVED, resolved_at=func.now())
            )

        self._save(save)

    def expect(self, names: Collection[str]) -> bool:
        """Who has never been seen counts as seen now. So a new job is not late before it can have
        run. False: ask again."""

        def save(session: Session) -> None:
            session.execute(
                insert(BackgroundSign)
                .values([{"name": name} for name in names])
                .on_conflict_do_nothing()
            )

        return self._save(save)

    def _save(self, write: Callable[[Session], object]) -> bool:
        try:
            with self._session_factory.begin() as session:
                write(session)
        except Exception as error:
            self._outage.failed(error)
            return False
        self._outage.worked()
        return True


def seen(session: Session) -> dict[str, tuple[datetime, int | None]]:
    rows = session.execute(
        select(BackgroundSign.name, BackgroundSign.seen_at, BackgroundSign.value)
    )
    return {name: (seen_at, value) for name, seen_at, value in rows}
