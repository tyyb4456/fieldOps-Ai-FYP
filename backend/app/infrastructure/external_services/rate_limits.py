"""How long a provider wants us to wait after "too many requests"."""

from datetime import timedelta

import httpx

# When it does not say for how long.
RATE_LIMIT_WAIT = timedelta(minutes=1)
LONGEST_RATE_LIMIT_WAIT = timedelta(hours=1)


def retry_after(response: httpx.Response) -> timedelta:
    try:
        wait = timedelta(seconds=int(response.headers["Retry-After"]))
    except (KeyError, ValueError, OverflowError):
        return RATE_LIMIT_WAIT
    return min(max(wait, timedelta(seconds=1)), LONGEST_RATE_LIMIT_WAIT)
