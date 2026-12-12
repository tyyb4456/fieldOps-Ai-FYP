"""Request ID, request log line, and the last-resort error response.

Plain ASGI rather than ``BaseHTTPMiddleware``, so streaming responses (Phase 5)
pass through untouched and context variables reach the route.
"""

import logging
import re
import time
from uuid import uuid4

from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.api.errors import unexpected_error_response
from app.infrastructure.observability.context import log_fields

REQUEST_ID_HEADER = "X-Request-ID"
_VALID_REQUEST_ID = re.compile(r"[A-Za-z0-9._-]{1,64}")

logger = logging.getLogger(__name__)


def resolve_request_id(supplied: str | None) -> str:
    """Keep a well-formed client ID; otherwise create one, so logs cannot be injected into."""
    if supplied and _VALID_REQUEST_ID.fullmatch(supplied):
        return supplied
    return f"req_{uuid4().hex}"


class RequestContextMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return

        request_id = resolve_request_id(Headers(scope=scope).get(REQUEST_ID_HEADER))
        started = time.perf_counter()
        status_code: int | None = None

        async def send_with_request_id(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = message["status"]
                MutableHeaders(scope=message)[REQUEST_ID_HEADER] = request_id
            await send(message)

        with log_fields(request_id=request_id):
            try:
                await self._app(scope, receive, send_with_request_id)
            except Exception:
                logger.exception("unhandled error")
                if status_code is not None:
                    raise  # The response already started; the server closes the connection.
                await unexpected_error_response()(scope, receive, send_with_request_id)
            finally:
                route = scope.get("route")
                logger.info(
                    "request finished",
                    extra={
                        "method": scope["method"],
                        # The template, not the raw path: "/complaints/{complaint_id}".
                        "route": getattr(route, "path", "unmatched"),
                        "status": status_code,
                        "duration_ms": round((time.perf_counter() - started) * 1000, 1),
                    },
                )
