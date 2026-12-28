"""Counts in Redis how often one person does something (ADR 0016).

A sliding window: each use has its time, and leaves the count when it is older than the window.
One script counts and adds, so two requests at the same moment cannot both take the last place.
The time comes from Redis, because several servers have several clocks.

A limit is a protection, and no reason to refuse work. So without Redis, or with a slow one,
everything is allowed, and after one short wait nobody asks it again for some seconds.
"""

import logging
import threading
import time
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any
from uuid import UUID, uuid4

import redis
from redis.backoff import NoBackoff
from redis.retry import Retry

from app.application.limits import Limited, Limits, limit_reached
from app.config import Settings

logger = logging.getLogger(__name__)

# In seconds. Redis is next to the app and answers within a millisecond.
TIMEOUT = 0.1
PAUSE = 5.0
_MINUTE = 60
_HOUR = 3600

# Returns 0, or the microseconds until there is a place again.
_TAKE = """
local clock = redis.call('TIME')
local now = tonumber(clock[1]) * 1000000 + tonumber(clock[2])
local window = tonumber(ARGV[1]) * 1000000
local most = tonumber(ARGV[2])
redis.call('ZREMRANGEBYSCORE', KEYS[1], '-inf', now - window)
local used = redis.call('ZCARD', KEYS[1])
if used >= most then
  local at = used - most
  local oldest = redis.call('ZRANGE', KEYS[1], at, at, 'WITHSCORES')
  return math.max(tonumber(oldest[2]) + window - now, 1)
end
redis.call('ZADD', KEYS[1], now, ARGV[3])
redis.call('EXPIRE', KEYS[1], tonumber(ARGV[1]))
return 0
"""


@dataclass(frozen=True, slots=True)
class Rule:
    most: int
    seconds: int


def rules_of(settings: Settings) -> Mapping[Limited, Rule]:
    return {
        Limited.REQUESTS: Rule(settings.requests_per_minute, _MINUTE),
        Limited.SEARCHES: Rule(settings.searches_per_minute, _MINUTE),
        Limited.COMPLAINTS: Rule(settings.complaints_per_hour, _HOUR),
        Limited.NOTES: Rule(settings.notes_per_hour, _HOUR),
        Limited.CANCELLATIONS: Rule(settings.cancellations_per_hour, _HOUR),
    }


class RedisLimits:
    def __init__(self, url: str, rules: Mapping[Limited, Rule]) -> None:
        self._rules = rules
        # Opens no connection yet. One try only: the normal client would try several times.
        self._client: Any = redis.Redis.from_url(
            url,
            socket_connect_timeout=TIMEOUT,
            socket_timeout=TIMEOUT,
            retry=Retry(NoBackoff(), 0),
        )
        self._take = self._client.register_script(_TAKE)
        self._lock = threading.Lock()
        # Until then nobody asks Redis. 0: it works.
        self._paused_until = 0.0

    def take(self, what: Limited, person: UUID | str | None) -> None:
        if person is None or not self._may_ask():
            return
        rule = self._rules[what]
        try:
            wait = int(
                self._take(
                    keys=[f"limit:{what.value}:{person}"],
                    args=[rule.seconds, rule.most, uuid4().hex],
                )
            )
        except redis.RedisError as error:
            self._pause(error)
            return
        self._works()
        if wait > 0:
            # The person is not in this line: the request has its own.
            logger.info("limit reached", extra={"limit": what.value})
            raise limit_reached(what, retry_after=wait / 1_000_000)

    def close(self) -> None:
        self._client.close()

    def _may_ask(self) -> bool:
        with self._lock:
            now = time.monotonic()
            if now < self._paused_until:
                return False
            if self._paused_until:
                # Only this one tries whether Redis is back. The others go on without waiting.
                self._paused_until = now + PAUSE
            return True

    def _pause(self, error: redis.RedisError) -> None:
        with self._lock:
            is_new = self._paused_until == 0
            self._paused_until = time.monotonic() + PAUSE
        if is_new:
            logger.warning(
                "no limits, because Redis cannot be reached",
                extra={"error_type": type(error).__name__},
            )

    def _works(self) -> None:
        with self._lock:
            was_away, self._paused_until = self._paused_until > 0, 0.0
        if was_away:
            logger.info("Redis is back, and with it the limits")


def build_limits(settings: Settings) -> Limits:
    return RedisLimits(settings.redis_url.get_secret_value(), rules_of(settings))
