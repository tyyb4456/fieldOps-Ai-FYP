"""Alembic, for the commands ``migrate`` and ``restore`` (ADR 0016).

On a server nobody runs Alembic itself: it does not know whether there is a backup, and its way back
deletes data.
"""

import time
from collections.abc import Callable

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from alembic.util import CommandError
from psycopg.errors import LockNotAvailable
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.pool import NullPool

from app.config import BACKEND, Settings

TRIES = 5
WAIT_S = 10.0


class TableIsBusyError(Exception):
    """Somebody else has held a table for the whole time."""


def _config(settings: Settings) -> Config:
    config = Config(BACKEND / "alembic.ini")
    config.attributes["database_url"] = settings.database_url.get_secret_value()
    return config


def newest_revision(settings: Settings) -> str:
    """Of this version of the app."""
    head = ScriptDirectory.from_config(_config(settings)).get_current_head()
    if head is None:
        raise RuntimeError("the app has no migrations")
    return head


def knows(settings: Settings, revision: str) -> bool:
    try:
        ScriptDirectory.from_config(_config(settings)).get_revision(revision)
    except CommandError:
        return False
    return True


def current_revision(settings: Settings) -> str | None:
    """None: the database has no tables of the app."""
    engine = create_engine(settings.database_url.get_secret_value(), poolclass=NullPool)
    with engine.connect() as connection:
        if not inspect(connection).has_table("alembic_version"):
            return None
        revision: str | None = connection.scalar(text("SELECT version_num FROM alembic_version"))
        return revision


def upgrade(
    settings: Settings, *, wait: Callable[[float], None] = time.sleep, tries: int = TRIES
) -> None:
    """To the newest one. Each migration is a transaction of its own: when one fails, the database
    is as it was after the one before, and this can be done again."""
    for left in reversed(range(tries)):
        try:
            command.upgrade(_config(settings), "head")
        except OperationalError as error:
            if not isinstance(error.orig, LockNotAvailable):
                raise
            if left == 0:
                raise TableIsBusyError from None
            wait(WAIT_S)
        else:
            return


def broken_indexes(settings: Settings) -> list[str]:
    """Built while people worked, and broken off. Nobody reads them, and each change writes them."""
    engine = create_engine(settings.database_url.get_secret_value(), poolclass=NullPool)
    with engine.connect() as connection:
        rows = connection.scalars(
            text("SELECT indexrelid::regclass::text FROM pg_index WHERE NOT indisvalid ORDER BY 1")
        )
        return list(rows)
