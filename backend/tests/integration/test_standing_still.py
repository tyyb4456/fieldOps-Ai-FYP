"""A database that does not refuse, and does not answer either (ADR 0016). Before, a thread waited
for it without an end, until the app had none left."""

import threading
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from psycopg import OperationalError as DriverError
from pydantic import SecretStr
from sqlalchemy import Engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.config import Settings
from app.infrastructure.checkpointing.factory import Checkpoints, setup_checkpointer
from app.infrastructure.database import limited
from app.infrastructure.database.engine import build_engine
from app.infrastructure.database.limited import LimitedConnection, allow_longer
from app.main import create_app
from tests.integration.proof.proxy import TcpProxy

pytestmark = pytest.mark.integration


@pytest.fixture
def proxy(db_settings: Settings) -> Iterator[TcpProxy]:
    url = make_url(db_settings.database_url.get_secret_value())
    made = TcpProxy(url.host or "localhost", url.port or 5432)
    try:
        yield made
    finally:
        made.close()


@pytest.fixture
def settings(db_settings: Settings, proxy: TcpProxy, monkeypatch: pytest.MonkeyPatch) -> Settings:
    """PostgreSQL stops a statement after 1 second, and the app waits for 1.5."""
    monkeypatch.setattr(limited, "MARGIN_S", 0.5)
    monkeypatch.setattr("app.infrastructure.checkpointing.factory.MARGIN_S", 0.5)
    url = make_url(db_settings.database_url.get_secret_value()).set(
        host="127.0.0.1", port=proxy.port
    )
    return db_settings.model_copy(
        update={
            "database_url": SecretStr(url.render_as_string(hide_password=False)),
            "db_statement_timeout_ms": 1000,
            "db_connect_timeout_s": 2,
        }
    )


@pytest.fixture
def engine(settings: Settings) -> Iterator[Engine]:
    made = build_engine(settings)
    yield made
    made.dispose()


def test_nobody_waits_without_an_end(engine: Engine, proxy: TcpProxy) -> None:
    with engine.connect() as connection:
        connection.execute(text("SELECT 1"))
        proxy.stand_still()
        started = time.monotonic()
        with pytest.raises(OperationalError, match="did not answer in time"):
            connection.execute(text("SELECT 2"))
        assert 1.4 < time.monotonic() - started < 3
    proxy.go_on()
    # The broken connection is thrown away, and with a new one all is well.
    with engine.connect() as connection:
        assert connection.scalar(text("SELECT 3")) == 3


def test_a_long_statement_is_stopped_by_postgresql(engine: Engine) -> None:
    """And the connection stays."""
    with engine.connect() as connection:
        before = connection.scalar(text("SELECT pg_backend_pid()"))
        with pytest.raises(OperationalError, match="statement timeout"):
            connection.execute(text("SELECT pg_sleep(5)"))
        connection.rollback()
        assert connection.scalar(text("SELECT pg_backend_pid()")) == before


def test_somebody_may_take_longer_but_not_the_next_one(engine: Engine) -> None:
    with Session(engine) as session:
        allow_longer(session, seconds=4)
        session.execute(text("SELECT pg_sleep(2)"))
        connection = session.connection().connection.driver_connection
        assert isinstance(connection, LimitedConnection)
        assert connection.answer_within_s == 4.5
    with Session(engine) as session:
        again = session.connection().connection.driver_connection
        assert again is connection
        assert isinstance(again, LimitedConnection)
        assert again.answer_within_s == 1.5
        with pytest.raises(OperationalError, match="statement timeout"):
            session.execute(text("SELECT pg_sleep(2)"))


def test_the_checkpoints_do_not_wait_either(settings: Settings, proxy: TcpProxy) -> None:
    setup_checkpointer(settings)
    checkpoints = Checkpoints(settings)
    asked = {"configurable": {"thread_id": "nobody", "checkpoint_ns": ""}}
    try:
        saver = checkpoints.saver()
        assert saver.get_tuple(asked) is None  # type: ignore[arg-type]
        proxy.stand_still()
        started = time.monotonic()
        with pytest.raises(DriverError):
            saver.get_tuple(asked)  # type: ignore[arg-type]
        assert time.monotonic() - started < 6
        proxy.go_on()
        assert saver.get_tuple(asked) is None  # type: ignore[arg-type]
    finally:
        proxy.go_on()
        checkpoints.close()


def test_the_app_says_that_it_is_alive_and_not_ready(settings: Settings, proxy: TcpProxy) -> None:
    """Also when more people ask than it has threads."""
    busy = settings.model_copy(update={"requests_at_once": 100})
    app = create_app(busy)

    @app.get("/asks")
    def asks() -> None:
        with app.state.engine.connect() as connection:
            connection.execute(text("SELECT 1"))

    with TestClient(app, raise_server_exceptions=False) as client:
        assert client.get("/health/ready").status_code == 200
        proxy.stand_still()
        with ThreadPoolExecutor(60) as people:
            answers = [people.submit(client.get, "/asks") for _ in range(60)]
            time.sleep(0.5)
            started = time.monotonic()
            assert client.get("/health/live").status_code == 200
            assert time.monotonic() - started < 0.5
            assert client.get("/health/ready").status_code == 503
            assert {answer.result(30).status_code for answer in answers} == {500}
        proxy.go_on()
        assert client.get("/health/ready").status_code == 200
        assert client.get("/asks").status_code == 200
    assert not [one for one in threading.enumerate() if one.name.startswith("run-")]
