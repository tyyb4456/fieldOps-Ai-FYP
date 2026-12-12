import pytest
from fastapi.testclient import TestClient

from app.api import health


def test_liveness_returns_ok(client: TestClient) -> None:
    response = client.get("/health/live")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "env": "test"}


@pytest.mark.parametrize(
    ("database", "redis", "http_status", "status"),
    [
        ("ok", "ok", 200, "ok"),
        ("ok", "failed", 200, "degraded"),
        ("failed", "ok", 503, "unavailable"),
        ("failed", "failed", 503, "unavailable"),
    ],
)
def test_readiness(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    database: str,
    redis: str,
    http_status: int,
    status: str,
) -> None:
    monkeypatch.setattr(health, "check_database", lambda _: database)
    monkeypatch.setattr(health, "check_redis", lambda _: redis)

    response = client.get("/health/ready")

    assert response.status_code == http_status
    assert response.json() == {"status": status, "checks": {"database": database, "redis": redis}}
