"""Liveness and readiness. Open endpoints, so they report states and never reasons."""

import logging
import threading
import time
from collections.abc import Callable
from typing import Literal

import redis
from anyio import CapacityLimiter, to_thread
from fastapi import APIRouter, Request, Response
from pydantic import BaseModel
from sqlalchemy import Engine, text

from app.api.v1.errors import ErrorResponse
from app.application.background_state import Level, alerts, level_of
from app.common.exceptions import ServiceUnavailableError
from app.config import Settings
from app.infrastructure.background_state import Expected, look
from app.infrastructure.observability.outages import Outage

logger = logging.getLogger(__name__)
_DATABASE = Outage(logger, "database check failed", "the database is back")
_REDIS = Outage(logger, "redis check failed", "Redis is back")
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
        _DATABASE.failed(exc)
        return "failed"
    _DATABASE.worked()
    return "ok"


def check_redis(url: str) -> CheckStatus:
    try:
        with redis.Redis.from_url(url, socket_connect_timeout=1, socket_timeout=1) as client:
            client.ping()
    except Exception as exc:
        _REDIS.failed(exc)
        return "failed"
    _REDIS.worked()
    return "ok"


def health_threads() -> CapacityLimiter:
    """Threads for these checks alone. With much to do all the others are busy, and somebody who
    gets no answer here would restart a server that works."""
    return CapacityLimiter(4)


async def _in_own_thread[AnswerT](request: Request, check: Callable[[], AnswerT]) -> AnswerT:
    limiter: CapacityLimiter = request.app.state.health_threads
    return await to_thread.run_sync(check, limiter=limiter)


@router.get("/live")
async def live(request: Request) -> Liveness:
    """The process is up. Does not touch dependencies, and needs no thread."""
    return Liveness(status="ok", env=request.app.state.settings.app_env.value)


@router.get("/ready", responses={503: {"model": Readiness}})
async def ready(request: Request, response: Response) -> Readiness:
    """Can this process serve requests?

    Only PostgreSQL decides. Without Redis the API still records decisions and
    the outbox holds the work (Doc 08 §6), so Redis only makes it "degraded".
    """
    state = request.app.state

    def look_at_both() -> dict[str, CheckStatus]:
        return {
            "database": check_database(state.engine),
            "redis": check_redis(state.settings.redis_url.get_secret_value()),
        }

    checks = await _in_own_thread(request, look_at_both)
    if checks["database"] == "failed":
        response.status_code = 503
        return Readiness(status="unavailable", checks=checks)
    return Readiness(status="ok" if checks["redis"] == "ok" else "degraded", checks=checks)


class Background(BaseModel):
    """One word. The command ``python -m app.commands state`` says why."""

    status: Level


class BackgroundCheck:
    """Asks at most every 30 seconds, however many strangers ask us."""

    def __init__(
        self,
        ask: Callable[[], Level],
        *,
        every_s: float = 30,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._ask = ask
        self._every_s = every_s
        self._clock = clock
        self._lock = threading.Lock()
        self._last: tuple[float, Level] | None = None

    def level(self) -> Level:
        last = self._last
        if last is not None and self._clock() - last[0] < self._every_s:
            return last[1]
        # One asks. The others get the last answer and never wait: they would use up the threads.
        if not self._lock.acquire(blocking=False):
            if last is None:
                raise ServiceUnavailableError()
            return last[1]
        try:
            level = self._ask()
            self._last = (self._clock(), level)
            return level
        finally:
            self._lock.release()


def background_check(settings: Settings, expected: Expected) -> BackgroundCheck:
    return BackgroundCheck(lambda: level_of(alerts(look(settings, expected))))


@router.get("/background", responses={503: {"model": Background | ErrorResponse}})
async def background(request: Request, response: Response) -> Background:
    """How the dispatcher, the workers and beat are. For a check from outside.

    `critical` comes with 503. The answer can be 30 seconds old."""
    check: BackgroundCheck = request.app.state.background
    level = check.level()
    if level is Level.CRITICAL:
        response.status_code = 503
    return Background(status=level)
