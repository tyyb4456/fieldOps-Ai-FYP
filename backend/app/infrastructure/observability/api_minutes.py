"""How many requests failed or were slow, for the state (ADR 0016).

Several processes answer requests, so each counts in its memory and adds it to a row in the database
every ten seconds. Such a row is also its sign of life, when nobody uses the app.

While the database is away the numbers wait. Nobody misses them then: the state says that the
database is away.
"""

import logging
import threading
from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID, uuid4

from sqlalchemy import create_engine, delete, func
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.pool import NullPool

from app.config import Settings
from app.infrastructure.database.models import ApiMinute
from app.infrastructure.observability.outages import Outage

logger = logging.getLogger(__name__)

EVERY_S = 10.0
# Longer than this is slow. Every list was measured with half of it (Doc 11 §14.4).
SLOW_S = 1.0
KEPT = timedelta(days=1)
_CLEANS_EVERY = 360


@dataclass(frozen=True, slots=True)
class Counted:
    requests: int = 0
    failed: int = 0
    slow: int = 0

    def __add__(self, other: "Counted") -> "Counted":
        return Counted(
            self.requests + other.requests, self.failed + other.failed, self.slow + other.slow
        )


class RequestCounts:
    """Of one process. Every request adds to it, so it does nothing else."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._counted = Counted()

    def add(self, *, failed: bool, seconds: float) -> None:
        self.put_back(Counted(1, int(failed), int(seconds > SLOW_S)))

    def put_back(self, counted: Counted) -> None:
        with self._lock:
            self._counted += counted

    def take(self) -> Counted:
        with self._lock:
            counted, self._counted = self._counted, Counted()
        return counted


class CountWriter:
    """A thread of its own, with a connection of its own: the others may all be busy just when it
    matters."""

    def __init__(
        self, settings: Settings, counts: RequestCounts, *, every_s: float = EVERY_S
    ) -> None:
        self._counts = counts
        self._every_s = every_s
        self._process: UUID = uuid4()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._go_on, name="api-minutes", daemon=True)
        self._times = 0
        self._outage = Outage(
            logger, "the numbers of the API cannot be saved", "the numbers of the API are saved"
        )
        self._engine = create_engine(
            settings.database_url.get_secret_value(),
            poolclass=NullPool,
            hide_parameters=True,
            connect_args={
                "connect_timeout": 5,
                "options": "-c statement_timeout=5000 -c timezone=UTC",
                "application_name": "fieldops-api-minutes",
            },
        )

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        """Does not wait: the last seconds are not worth it."""
        self._stop.set()

    def _go_on(self) -> None:
        # The first one soon, so that a new process is seen. Not at once: a test is over by then.
        wait = min(2.0, self._every_s)
        while not self._stop.wait(wait):
            wait = self._every_s
            self.write()

    def write(self) -> None:
        """Never raises."""
        counted = self._counts.take()
        now = func.date_trunc("minute", func.now())
        row = insert(ApiMinute).values(
            minute=now,
            process=self._process,
            requests=counted.requests,
            failed=counted.failed,
            slow=counted.slow,
        )
        saved = row.on_conflict_do_update(
            index_elements=[ApiMinute.minute, ApiMinute.process],
            set_={
                "seen_at": func.now(),
                "requests": ApiMinute.requests + row.excluded.requests,
                "failed": ApiMinute.failed + row.excluded.failed,
                "slow": ApiMinute.slow + row.excluded.slow,
            },
        )
        try:
            with self._engine.begin() as connection:
                connection.execute(saved)
                if self._times % _CLEANS_EVERY == 0:
                    connection.execute(
                        delete(ApiMinute).where(ApiMinute.minute < func.now() - KEPT)
                    )
        except Exception as error:
            self._counts.put_back(counted)
            self._outage.failed(error)
            return
        self._times += 1
        self._outage.worked()
