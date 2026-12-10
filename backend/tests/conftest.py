from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from app.config import AppEnv, Settings
from app.main import create_app


@pytest.fixture
def settings() -> Settings:
    return Settings(app_env=AppEnv.TEST, _env_file=None)


@pytest.fixture
def client(settings: Settings) -> Iterator[TestClient]:
    with TestClient(create_app(settings)) as test_client:
        yield test_client
