"""Liveness and readiness. Open endpoints, so they report states and never reasons."""

import logging
from typing import Literal

import redis
from fastapi import APIRouter, Request, Response
from pydantic import BaseModel
from sqlalchemy import Engine, text

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/health", tags=["health"])

CheckStatus = Literal["ok", "failed"]


class Liveness(BaseModel):
    status: Literal["ok"]
    env: str


class Readiness(BaseModel):
    status: Literal["ok", "degraded", "unavailable"]
    checks: dict[str, CheckStatus]


def check_database(engine: Engine) -> CheckStatus:
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
    except Exception as exc:
        logger.warning("database check failed", extra={"error_type": type(exc).__name__})
        return "failed"
    return "ok"


def check_redis(url: str) -> CheckStatus:
    try:
        with redis.Redis.from_url(url, socket_connect_timeout=1, socket_timeout=1) as client:
            client.ping()
    except Exception as exc:
        logger.warning("redis check failed", extra={"error_type": type(exc).__name__})
        return "failed"
    return "ok"


@router.get("/live")
def live(request: Request) -> Liveness:
    """The process is up. Does not touch dependencies."""
    return Liveness(status="ok", env=request.app.state.settings.app_env.value)


@router.get("/ready", responses={503: {"model": Readiness}})
def ready(request: Request, response: Response) -> Readiness:
    """Can this process serve requests?

    Only PostgreSQL decides. Without Redis the API still records decisions and
    the outbox holds the work (Doc 08 §6), so Redis only makes it "degraded".
    """
    state = request.app.state
    checks: dict[str, CheckStatus] = {
        "database": check_database(state.engine),
        "redis": check_redis(state.settings.redis_url.get_secret_value()),
    }
    if checks["database"] == "failed":
        response.status_code = 503
        return Readiness(status="unavailable", checks=checks)
    return Readiness(status="ok" if checks["redis"] == "ok" else "degraded", checks=checks)
