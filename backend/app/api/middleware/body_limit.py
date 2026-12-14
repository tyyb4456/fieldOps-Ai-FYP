"""Stops a request whose body is too large, before anybody has read it.

The framework reads a whole form before it looks who is calling. Without this limit, somebody
without an account could fill the disk of the server. Plain ASGI, like ``request_context.py``.
"""

from starlette.datastructures import Headers
from starlette.exceptions import HTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.api.errors import error_response
from app.domain.setup.imports import MAX_FILE_BYTES

# The largest file, and the rest of the form around it.
MAX_BODY_BYTES = MAX_FILE_BYTES + 100 * 1024


class BodyLimitMiddleware:
    def __init__(self, app: ASGIApp, *, limit: int = MAX_BODY_BYTES) -> None:
        self._app = app
        self._limit = limit

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return
        announced = Headers(scope=scope).get("content-length", "")
        if announced.isdigit() and int(announced) > self._limit:
            refusal = error_response(413, "PAYLOAD_TOO_LARGE", "The request is too large.")
            await refusal(scope, receive, send)
            return

        received = 0

        async def receive_within_limit() -> Message:
            # A request can also come in pieces, without saying its size.
            nonlocal received
            message = await receive()
            received += len(message.get("body", b""))
            if received > self._limit:
                raise HTTPException(413)
            return message

        await self._app(scope, receive_within_limit, send)
