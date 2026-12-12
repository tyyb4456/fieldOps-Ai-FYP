from collections.abc import Iterator

import pytest
from alembic import command
from pydantic import SecretStr
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.config import AppEnv, Settings
from app.infrastructure.database.engine import build_engine, build_session_factory
from tests.integration.databases import alembic_config, temporary_database
from tests.integration.world import World, build_world


@pytest.fixture(scope="session")
def db_settings() -> Iterator[Settings]:
    """Settings for one migrated database shared by the run.

    Tests commit for real. They do not clean up, because each one builds its own
    organizations, and the whole database is dropped at the end.
    """
    with temporary_database() as url:
        command.upgrade(alembic_config(url), "head")
        yield Settings(app_env=AppEnv.TEST, database_url=SecretStr(url), _env_file=None)


@pytest.fixture(scope="session")
def db_engine(db_settings: Settings) -> Iterator[Engine]:
    engine = build_engine(db_settings)
    yield engine
    engine.dispose()


@pytest.fixture(scope="session")
def session_factory(db_engine: Engine) -> sessionmaker[Session]:
    return build_session_factory(db_engine)


@pytest.fixture
def org_a(session_factory: sessionmaker[Session]) -> World:
    return build_world(session_factory)


@pytest.fixture
def org_b(session_factory: sessionmaker[Session]) -> World:
    return build_world(session_factory)
