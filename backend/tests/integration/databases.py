"""Throwaway databases on the local or CI PostgreSQL server.

Tests never use the development database: each one is created with a random
name and dropped afterwards.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from app.config import Settings

BACKEND_DIR = Path(__file__).resolve().parents[2]


@contextmanager
def temporary_database(copy_of: str | None = None) -> Iterator[str]:
    """Create an empty database, or a copy of one that nobody is connected to. Yield its URL, and
    drop it."""
    server = make_url(Settings().database_url.get_secret_value())
    name = f"fieldops_test_{uuid4().hex[:12]}"
    template = "template0" if copy_of is None else make_url(copy_of).database
    admin = create_engine(server, isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as connection:
            connection.execute(text(f'CREATE DATABASE "{name}" TEMPLATE "{template}"'))
        yield server.set(database=name).render_as_string(hide_password=False)
    finally:
        with admin.connect() as connection:
            connection.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        admin.dispose()


def alembic_config(database_url: str) -> Config:
    config = Config(BACKEND_DIR / "alembic.ini")
    config.attributes["database_url"] = database_url
    return config
