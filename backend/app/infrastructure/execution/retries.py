"""Which errors pass by themselves, and how long to wait (Doc 08 §11, Doc 11 §12.2).

Passing errors are tried again with growing, random waits, so that many failed tasks do not all
come back at the same moment. Everything else is permanent: trying again would give the same
result, so it goes to ``task_failures`` at once.
"""

import random

import psycopg
from psycopg_pool import PoolTimeout
from sqlalchemy.exc import DBAPIError
from sqlalchemy.exc import OperationalError as SqlOperationalError
from sqlalchemy.exc import TimeoutError as SqlPoolTimeout

from app.common.exceptions import ServiceUnavailableError

# The busy and lost lease are here too (both are ServiceUnavailableError).
TRANSIENT_ERRORS: tuple[type[BaseException], ...] = (
    ServiceUnavailableError,
    psycopg.OperationalError,
    psycopg.InterfaceError,
    PoolTimeout,
    SqlOperationalError,
    SqlPoolTimeout,
    TimeoutError,
    ConnectionError,
)


def is_transient(error: BaseException) -> bool:
    if isinstance(error, TRANSIENT_ERRORS):
        return True
    return isinstance(error, DBAPIError) and error.connection_invalidated


def jittered(seconds: float, rng: random.Random | None = None) -> float:
    """A random wait between half and all of ``seconds``."""
    return (rng or random).uniform(seconds / 2, seconds)
