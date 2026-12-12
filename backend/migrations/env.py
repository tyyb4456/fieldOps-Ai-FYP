"""Alembic environment.

Run from ``backend/``: ``uv run alembic upgrade head``. Tests and tools can pass
their own database URL with ``config.attributes["database_url"]``.
"""

from alembic import context
from sqlalchemy import create_engine, pool

import app.infrastructure.database.models  # noqa: F401 - registers the tables
from app.config import get_settings
from app.infrastructure.database.base import Base


def run_migrations() -> None:
    url = context.config.attributes.get("database_url")
    if url is None:
        url = get_settings().database_url.get_secret_value()

    engine = create_engine(url, poolclass=pool.NullPool, hide_parameters=True)
    with engine.connect() as connection:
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
