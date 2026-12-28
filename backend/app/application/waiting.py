"""How long a worker waits before it asks another service again (Doc 08 §14)."""

import random
from datetime import timedelta

# With these waits, about an hour after the first attempt.
MAX_ATTEMPTS = 8
FIRST_RETRY = timedelta(seconds=30)
LONGEST_RETRY = timedelta(minutes=30)
# While a restore has not ended (ADR 0016), nothing is sent by itself. So often it is asked again.
HELD_FOR = timedelta(minutes=5)


def wait_after(attempt: int) -> timedelta:
    doubled = FIRST_RETRY
    for _ in range(1, attempt):
        doubled = min(doubled * 2, LONGEST_RETRY)
    return doubled


def spread(wait: timedelta) -> timedelta:
    """Hundreds of messages can wait for the same moment."""
    return wait + timedelta(seconds=random.uniform(0, 20))  # noqa: S311 - not a secret
