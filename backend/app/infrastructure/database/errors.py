"""Turns driver errors into application errors, so SQL details never leave this layer."""

from psycopg import errors as pg
from sqlalchemy.exc import DBAPIError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from sqlalchemy.orm.exc import StaleDataError

from app.common.exceptions import (
    AppError,
    ConflictError,
    DuplicateResourceError,
    InvalidReferenceError,
    ServiceUnavailableError,
    StaleVersionError,
)


def translate_database_error(error: BaseException) -> AppError | None:
    """Return the matching application error, or None for a bug that should be a 500."""
    if isinstance(error, StaleDataError):
        return StaleVersionError()
    if isinstance(error, PoolTimeoutError):
        return ServiceUnavailableError()
    if not isinstance(error, DBAPIError):
        return None

    original = error.orig
    if isinstance(original, pg.UniqueViolation):
        return DuplicateResourceError()
    if isinstance(original, pg.ForeignKeyViolation):
        return InvalidReferenceError()
    if isinstance(original, pg.SerializationFailure | pg.DeadlockDetected | pg.LockNotAvailable):
        return ConflictError("Another change happened at the same time. Try again.")
    if isinstance(original, pg.OperationalError | pg.InterfaceError):
        # Connection lost, server shutting down, statement timeout.
        return ServiceUnavailableError()
    return None  # Check and NOT NULL violations mean our validation missed something.
