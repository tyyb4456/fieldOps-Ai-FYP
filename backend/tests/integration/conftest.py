from collections.abc import Iterator

import pytest
from alembic import command
from fastapi import FastAPI
from pydantic import SecretStr
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.api.auth import build_auth
from app.config import AppEnv, Settings
from app.infrastructure.checkpointing.factory import setup_checkpointer
from app.infrastructure.database.engine import build_engine, build_session_factory
from app.main import create_app
from tests.clerk import build_verifier, key_server
from tests.integration.databases import alembic_config, temporary_database
from tests.integration.signin import KEY, FakeClerk
from tests.integration.world import World, build_world


@pytest.fixture(scope="session")
def db_settings(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Settings]:
    """Settings for one migrated database shared by the run.

    Tests commit for real. They do not clean up, because each one builds its own
    organizations, and the whole database is dropped at the end.
    """
    with temporary_database() as url:
        command.upgrade(alembic_config(url), "head")
        settings = Settings(
            app_env=AppEnv.TEST,
            database_url=SecretStr(url),
            storage_folder=tmp_path_factory.mktemp("storage"),
            # Nobody listens there, so no test can send something to a worker on this computer.
            redis_url=SecretStr("redis://localhost:1/0"),
            _env_file=None,
        )
        # The deploy step after the migrations (Doc 06 §8).
        setup_checkpointer(settings)
        yield settings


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


@pytest.fixture
def clerk() -> FakeClerk:
    return FakeClerk()


@pytest.fixture
def signed_in_app(db_settings: Settings, clerk: FakeClerk) -> Iterator[FastAPI]:
    """The real application. Only Clerk is replaced: local signing keys, and a fake API."""
    app = create_app(db_settings)
    with key_server(KEY) as server:
        app.state.auth = build_auth(build_verifier(server), clerk, app.state.session_factory)
        yield app
