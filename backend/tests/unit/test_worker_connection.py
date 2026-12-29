"""A lost connection to Redis must not end a worker (ADR 0016). ``app/workers/connection.py`` says
what happened."""

from typing import Any

import pytest
from pydantic import SecretStr

from app.config import Settings
from app.workers.celery_app import build_celery


@pytest.fixture
def connection() -> Any:
    settings = Settings(redis_url=SecretStr("redis://localhost:6379/0"), _env_file=None)
    # Nothing is opened here.
    return build_celery(settings).connection_for_read()


def test_a_closed_channel_is_a_lost_connection(connection: Any) -> None:
    transport = connection.get_transport_cls()(client=connection)
    channel = object.__new__(transport.Channel)
    transport.client = None
    for closed in (None, transport):
        channel.connection = closed
        with pytest.raises(transport.connection_errors, match="closed"):
            channel._connparams()


def test_an_open_channel_knows_its_address(connection: Any) -> None:
    transport = connection.get_transport_cls()(client=connection)
    channel = object.__new__(transport.Channel)
    channel.connection = transport
    channel._closing = True
    assert channel._connparams()["host"] == "localhost"
