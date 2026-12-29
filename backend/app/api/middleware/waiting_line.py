"""A line for requests, and a clear answer when it is too long (ADR 0016).

A process works on so many requests at once. The others wait here, the first one first. Before,
they shared the threads: each step of a request waited behind the steps of all others, so with too
many people everybody waited for 10 seconds and more, and nobody was told.

Who has waited for ``LONGEST_WAIT_S`` gets a 503 with ``VERY_BUSY`` and the time after which another
try makes sense. Nothing was done then, so trying again is safe.

A place in the line counts from the moment when the whole request is there. So a slow phone that
sends a photo holds nobody up. It ends with the start of the answer, so an open stream holds nobody
up either. ``/health`` never waits: otherwise somebody would restart a server that only has a lot
to do. Plain ASGI, like ``request_context.py``.
"""

import asyncio
import random

from starlette.datastructures import Headers
from starlette.exceptions import HTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.api.errors import http_error_response

LONGEST_WAIT_S = 5.0
_WITHOUT_A_LINE = "/health/"


class _Place:
    """Of one request."""

    def __init__(self, line: asyncio.Semaphore, longest_wait_s: float) -> None:
        self._line = line
        self._longest_wait_s = longest_wait_s
        self._has_it = False

    async def take(self) -> None:
        """Raises ``TimeoutError``."""
        async with asyncio.timeout(self._longest_wait_s):
            await self._line.acquire()
        self._has_it = True

    def give_back(self) -> None:
        if self._has_it:
            self._has_it = False
            self._line.release()


def _too_busy() -> HTTPException:
    # Not the same for everybody, or they would all come back together.
    seconds = random.randint(3, 10)  # noqa: S311 - not for a secret
    return HTTPException(503, headers={"Retry-After": str(seconds)})


def _has_body(scope: Scope) -> bool:
    headers = Headers(scope=scope)
    return headers.get("content-length", "0") != "0" or "transfer-encoding" in headers


class WaitingLineMiddleware:
    def __init__(
        self, app: ASGIApp, *, at_once: int, longest_wait_s: float = LONGEST_WAIT_S
    ) -> None:
        self._app = app
        self._line = asyncio.Semaphore(at_once)
        self._longest_wait_s = longest_wait_s

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["path"].startswith(_WITHOUT_A_LINE):
            await self._app(scope, receive, send)
            return
        place = _Place(self._line, self._longest_wait_s)

        async def receive_and_then_wait() -> Message:
            message = await receive()
            if message["type"] == "http.request" and not message.get("more_body", False):
                try:
                    await place.take()
                except TimeoutError:
                    raise _too_busy() from None
            return message

        async def send_and_leave(message: Message) -> None:
            if message["type"] == "http.response.start":
                place.give_back()
            await send(message)

        try:
            if _has_body(scope):
                await self._app(scope, receive_and_then_wait, send_and_leave)
                return
            try:
                await place.take()
            except TimeoutError:
                await http_error_response(_too_busy())(scope, receive, send)
                return
            await self._app(scope, receive, send_and_leave)
        finally:
            place.give_back()
