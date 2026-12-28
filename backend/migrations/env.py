"""Alembic environment.

Run from ``backend/``: ``uv run alembic upgrade head``. On a server only
``python -m app.commands migrate`` (ADR 0016). Tests and tools can pass their own database URL with
``config.attributes["database_url"]``.
"""

from alembic import context
from sqlalchemy import create_engine, pool, text

import app.infrastructure.database.models  # noqa: F401 - registers the tables
from app.config import get_settings
from app.infrastructure.database.base import Base
from app.infrastructure.database.one_at_a_time import LOCK_WAIT, TAKE, SomebodyElseError


def _url() -> str:
    given: str | None = context.config.attributes.get("database_url")
    if given is not None:
        return given
    settings = get_settings()
    if settings.is_deployed:
        # Nobody has looked whether there is a backup. And a way back deletes data.
        raise SystemExit(
            "On a server the database is changed only with: python -m app.commands migrate"
        )
    return settings.database_url.get_secret_value()


def run_migrations() -> None:
    engine = create_engine(
        _url(),
        poolclass=pool.NullPool,
        hide_parameters=True,
        # Whoever waits for a heavy lock makes everybody wait who comes after. So it gives up soon,
        # and nothing has happened.
        connect_args={"options": f"-c lock_timeout={LOCK_WAIT}"},
    )
    with engine.connect() as connection:
        if not connection.scalar(text(TAKE)):
            raise SomebodyElseError()
        connection.commit()
        # Only the default schema is compared. LangGraph owns the tables in the
        # "langgraph" schema (Phase 7, Doc 06 §8), and Alembic must not touch them.
        context.configure(
            connection=connection,
            target_metadata=Base.metadata,
            compare_type=True,
            compare_server_default=True,
            include_schemas=False,
            transaction_per_migration=True,
        )
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()


if context.is_offline_mode():
    raise SystemExit("Offline SQL generation is not supported. Run against a database.")
run_migrations()
