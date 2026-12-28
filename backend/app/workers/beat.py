"""Beat, with a sign of life (ADR 0016).

It can stop without an error, for example while it waits for something for ever. Then ``tick`` is
not called any more, and its row in the database gets old. Without Redis it waits inside of
``tick`` too: then the state says that Redis is away, and nothing about beat.
"""

from functools import cached_property
from typing import override

from celery.beat import Scheduler

from app.config import get_settings
from app.infrastructure.database.engine import build_engine, build_session_factory
from app.infrastructure.execution.signs import BEAT, Signs, job_sign
from app.workers.jobs import REGULAR_JOBS


class SigningScheduler(Scheduler):  # type: ignore[misc]
    """Celery makes it, so it gets its settings itself."""

    _has_said_what_to_expect = False

    @cached_property
    def _signs(self) -> Signs:
        settings = get_settings().model_copy(update={"db_pool_size": 1, "db_max_overflow": 0})
        return Signs(build_session_factory(build_engine(settings)))

    @override
    def tick(self, *args: object, **kwargs: object) -> float:
        if not self._has_said_what_to_expect:
            self._has_said_what_to_expect = self._signs.expect(
                [job_sign(job.name) for job in REGULAR_JOBS]
            )
        self._signs.give(BEAT)
        seconds: float = super().tick(*args, **kwargs)
        return seconds
