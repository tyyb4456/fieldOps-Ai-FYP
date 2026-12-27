"""Smoke tests for the local services in docker-compose.yml.

Run with: uv run pytest -m integration  (needs `docker compose up -d`)
"""

import pytest
import redis
from sqlalchemy import create_engine, text

from app.config import Settings

pytestmark = pytest.mark.integration


def test_postgres_is_reachable_and_has_pgvector() -> None:
    settings = Settings()
    engine = create_engine(settings.database_url.get_secret_value())
    try:
        with engine.connect() as conn:
            version = conn.execute(
                text("SELECT extversion FROM pg_extension WHERE extname = 'vector'")
            ).scalar_one_or_none()
    finally:
        engine.dispose()

    assert version is not None, "pgvector extension is not installed"


def test_redis_is_reachable() -> None:
    client = redis.Redis.from_url(Settings().redis_url.get_secret_value())
    try:
        assert client.ping() is True
    finally:
        client.close()
