"""The limits for one person, without Redis (ADR 0016, Part D)."""

import logging
import socket
import threading
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import pytest

from app.application.limits import Limited, check_hourly, too_many
from app.common.exceptions import RateLimitedError
from app.config import Settings
from app.infrastructure.limits import PAUSE, TIMEOUT, RedisLimits, rules_of

NOW = datetime(2026, 12, 28, 12, 0, tzinfo=UTC)
RULES = rules_of(Settings(_env_file=None))
MESSAGE = "Too many files in one hour."


def _ago(*minutes: int) -> list[datetime]:
    return [NOW - timedelta(minutes=one) for one in minutes]


def _refusal(times: list[datetime], per_hour: int, wanted: int = 1) -> RateLimitedError:
    with pytest.raises(RateLimitedError) as refused:
        check_hourly(times, per_hour, MESSAGE, now=NOW, wanted=wanted)
    return refused.value


def test_the_limits_of_the_owner() -> None:
    """The numbers of ADR 0016, decision 6."""
    assert {what.value: (rule.most, rule.seconds) for what, rule in RULES.items()} == {
        "requests": (300, 60),
        "searches": (20, 60),
        "complaints": (10, 3600),
        "notes": (20, 3600),
        "cancellations": (10, 3600),
    }


def test_the_last_one_that_is_possible() -> None:
    check_hourly(_ago(50, 10), 3, MESSAGE, now=NOW)
    refused = _refusal(_ago(10, 50, 20), 3)
    assert refused.details == {"remaining": 0, "retry_after_seconds": 600}
    assert refused.message == "Too many files in one hour. Try again in 10 minutes."


def test_several_at_once() -> None:
    # One is possible now. For two, the oldest must be over.
    assert _refusal(_ago(30, 50), 3, wanted=2).details == {
        "remaining": 1,
        "retry_after_seconds": 600,
    }
    # For all three, both.
    assert _refusal(_ago(30, 50), 3, wanted=3).details["retry_after_seconds"] == 1800
    # And that is never possible, so nobody is told to wait.
    never = _refusal(_ago(30), 3, wanted=4)
    assert (never.details, never.message) == ({"remaining": 2}, MESSAGE)


@pytest.mark.parametrize(
    ("seconds", "words"),
    [
        (0.2, "1 second"),
        (2, "2 seconds"),
        (90, "90 seconds"),
        (91, "2 minutes"),
        (3600, "60 minutes"),
    ],
)
def test_when_to_try_again_in_words(seconds: float, words: str) -> None:
    assert too_many("No.", retry_after=seconds).message == f"No. Try again in {words}."


# --- Redis is away, or slow -----------------------------------------------------------------


def _warnings(caplog: pytest.LogCaptureFixture) -> int:
    return sum(one.levelno == logging.WARNING for one in caplog.records)


def test_without_redis_everything_is_allowed(caplog: pytest.LogCaptureFixture) -> None:
    limits = RedisLimits("redis://localhost:1/0", RULES)
    for _ in range(RULES[Limited.COMPLAINTS].most + 5):
        limits.take(Limited.COMPLAINTS, "somebody")
    # One line, and not one for each request.
    assert _warnings(caplog) == 1
    assert "somebody" not in caplog.text


@pytest.fixture
def silent() -> Iterator[tuple[str, list[socket.socket]]]:
    """Something that takes the connection and never answers."""
    accepted: list[socket.socket] = []
    with socket.create_server(("127.0.0.1", 0)) as server:

        def accept() -> None:
            while True:
                try:
                    accepted.append(server.accept()[0])
                except OSError:
                    return

        threading.Thread(target=accept, daemon=True).start()
        yield f"redis://127.0.0.1:{server.getsockname()[1]}/0", accepted
        server.shutdown(socket.SHUT_RDWR)
    for one in accepted:
        one.close()


def test_a_slow_redis_costs_one_short_wait(silent: tuple[str, list[socket.socket]]) -> None:
    address, accepted = silent
    limits = RedisLimits(address, RULES)

    started = time.monotonic()
    limits.take(Limited.REQUESTS, "somebody")
    assert time.monotonic() - started < TIMEOUT * 5

    started = time.monotonic()
    for _ in range(100):
        limits.take(Limited.REQUESTS, "somebody")
    assert time.monotonic() - started < TIMEOUT
    assert len(accepted) == 1


def test_after_the_pause_only_one_asks_again(
    silent: tuple[str, list[socket.socket]], monkeypatch: pytest.MonkeyPatch
) -> None:
    address, accepted = silent
    limits = RedisLimits(address, RULES)
    limits.take(Limited.REQUESTS, "somebody")
    later = time.monotonic() + PAUSE + 1
    monkeypatch.setattr("app.infrastructure.limits.time.monotonic", lambda: later)

    with ThreadPoolExecutor(10) as pool:
        list(pool.map(lambda _: limits.take(Limited.REQUESTS, "somebody"), range(10)))
    assert len(accepted) == 2


def test_our_own_work_has_no_limit() -> None:
    class Never(RedisLimits):
        def _may_ask(self) -> bool:
            raise AssertionError("nobody should be counted")

    Never("redis://localhost:1/0", RULES).take(Limited.SEARCHES, None)
