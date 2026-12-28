"""One problem is a few lines in the log, and not one for each request (ADR 0016).

The first failure is written at once, then one line every ten minutes with how many there were,
and one line when it is over.
"""

import logging
import threading
import time
from collections.abc import Callable

EVERY_S = 600.0


class Outage:
    """Of one thing that can be away, in one process."""

    def __init__(
        self,
        logger: logging.Logger,
        away: str,
        back: str,
        *,
        level: int = logging.WARNING,
        every_s: float = EVERY_S,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._logger = logger
        self._away = away
        self._back = back
        self._level = level
        self._every_s = every_s
        self._clock = clock
        self._lock = threading.Lock()
        self._since: float | None = None
        self._last = 0.0
        self._times = 0

    def failed(self, error: BaseException | str, **fields: object) -> None:
        """Only the kind of the error is written: its text could contain anything."""
        with self._lock:
            now = self._clock()
            self._times += 1
            if self._since is None:
                self._since = now
            elif now - self._last < self._every_s:
                return
            self._last = now
            times, seconds = self._times, round(now - self._since)
        kind = error if isinstance(error, str) else type(error).__name__
        self._logger.log(
            self._level,
            self._away,
            extra={**fields, "error_type": kind, "times": times, "seconds": seconds},
        )

    def worked(self) -> None:
        if self._since is None:
            return  # Nearly always, so without the lock.
        with self._lock:
            if self._since is None:
                return
            times, seconds = self._times, round(self._clock() - self._since)
            self._since, self._times = None, 0
        self._logger.info(self._back, extra={"times": times, "seconds": seconds})
