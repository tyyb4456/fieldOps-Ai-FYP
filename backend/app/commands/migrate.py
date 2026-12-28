"""``python -m app.commands migrate``: changes the database of a server for a new version of the app
(ADR 0016). For development, ``alembic`` itself is fine too."""

import sys
from datetime import UTC, datetime

from sqlalchemy import create_engine, select
from sqlalchemy.pool import NullPool

from app.config import Settings
from app.domain.backups import FRESH_FOR_A_RELEASE
from app.infrastructure.checkpointing.factory import setup_checkpointer
from app.infrastructure.database.migrations import (
    TableIsBusyError,
    broken_indexes,
    current_revision,
    newest_revision,
    upgrade,
)
from app.infrastructure.database.models import BackgroundSign
from app.infrastructure.database.one_at_a_time import SomebodyElseError
from app.infrastructure.execution.signs import BACKUP


def _has_fresh_backup(settings: Settings) -> bool:
    engine = create_engine(settings.database_url.get_secret_value(), poolclass=NullPool)
    with engine.connect() as connection:
        seen_at: datetime | None = connection.scalar(
            select(BackgroundSign.seen_at).where(BackgroundSign.name == BACKUP)
        )
    return seen_at is not None and datetime.now(UTC) - seen_at < FRESH_FOR_A_RELEASE


def migrate(settings: Settings) -> int:
    before, newest = current_revision(settings), newest_revision(settings)
    if (
        before not in (None, newest)
        and settings.expects_backups
        and not _has_fresh_backup(settings)
    ):
        print(
            "There is no backup of the last hour. Nothing was changed.\n"
            "First: python -m app.commands backup --before-release",
            file=sys.stderr,
        )
        return 1
    try:
        upgrade(settings)
        setup_checkpointer(settings)
    except (TableIsBusyError, SomebodyElseError) as error:
        why = (
            "Somebody uses a table for a long time." if isinstance(error, TableIsBusyError) else ""
        )
        print(f"{why or error} Try it again.", file=sys.stderr)
        return _stands_at(settings)
    except Exception as error:  # The operator needs a clear line and an exit code.
        print(f"A migration failed: {type(error).__name__}.", file=sys.stderr)
        return _stands_at(settings)
    if broken := broken_indexes(settings):
        print(f"These indexes were not finished: {', '.join(broken)}.", file=sys.stderr)
        return 1
    print(f"The database has the version {newest}, and the checkpoint tables are ready.")
    return 0


def _stands_at(settings: Settings) -> int:
    print(
        f"The database is complete at the version {current_revision(settings) or 'none'}."
        " Migrations before the failed one stay. Put the cause right and do this again, or go on"
        " with the old version of the app. Never go back with alembic downgrade: it deletes data.",
        file=sys.stderr,
    )
    return 1
