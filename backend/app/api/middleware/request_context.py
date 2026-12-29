"""Request ID, the one log line of each request, and the last-resort error response.

Plain ASGI rather than ``BaseHTTPMiddleware``, so streaming responses (Phase 5)
pass through untouched and context variables reach the route.
"""

import logging
import time
from uuid import UUID, uuid4

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.api.errors import VERY_BUSY, unexpected_error_response
from app.infrastructure.observability.api_minutes import RequestCounts
from app.infrastructure.observability.context import current_log_fields, log_fields

REQUEST_ID_HEADER = "X-Request-ID"
# In an address, these names mean something else than in the log.
_OTHER_NAMES = {
    "request_id": "information_request_id",
    "run_id": "chat_run_id",
    "operation_id": "job_id",
}
_HEALTH = "/health/"

logger = logging.getLogger(__name__)


def new_request_id() -> str:
    """Always our own. What a client sends would end up in the log, in the audit and in messages
    to the workers: it can hold a name, and two requests can share it (ADR 0016)."""
    return f"req_{uuid4().hex}"


def route_template(scope: Scope) -> str:
    """The template, not the raw path: ``/api/v1/complaints/{complaint_id}``.

    ``scope["route"]`` does not know the prefix its router was included with. FastAPI keeps
    the full path in its own part of the scope.
    """
    included = scope.get("fastapi", {}).get("effective_route_context")
    path = getattr(included, "path", None) or getattr(scope.get("route"), "path", None)
    return path or "unmatched"


def ids_in_path(scope: Scope) -> dict[str, str]:
    """The records that the address names. Only real IDs: anybody can write anything there."""
    found: dict[str, str] = {}
    for name, value in scope.get("path_params", {}).items():
        try:
            found[_OTHER_NAMES.get(name, name)] = str(UUID(str(value)))
        except ValueError:
            continue
    return found


def _count(scope: Scope, status: int | None, seconds: float) -> None:
    """For the state. ``VERY_BUSY`` is no error of ours: it means that everybody has to wait."""
    was_busy = current_log_fields().get("error_code") == VERY_BUSY
    counts: RequestCounts = scope["app"].state.counts
    counts.add(failed=(status is None or status >= 500) and not was_busy, seconds=seconds)


class RequestContextMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return

        request_id = new_request_id()
        started = time.perf_counter()
        # When the whole request was there, and when its answer began. So a slow phone that sends a
        # photo, and an open stream, do not count as a slow app.
        complete, answered = started, None
        status_code: int | None = None

        async def receive_and_look() -> Message:
            nonlocal complete
            message = await receive()
            if message["type"] == "http.request" and answered is None:
                complete = time.perf_counter()
            return message

        async def send_with_request_id(message: Message) -> None:
            nonlocal status_code, answered
            if message["type"] == "http.response.start":
                status_code = message["status"]
                answered = time.perf_counter()
                MutableHeaders(scope=message)[REQUEST_ID_HEADER] = request_id
            await send(message)

        with log_fields(request_id=request_id):
            try:
                await self._app(scope, receive_and_look, send_with_request_id)
            except Exception:
                logger.exception("unhandled error")
                if status_code is not None:
                    raise  # The response already started; the server closes the connection.
                await unexpected_error_response()(scope, receive, send_with_request_id)
            finally:
                route = route_template(scope)
                # Somebody asks for the health every few seconds, also while something is away.
                if not route.startswith(_HEALTH):
                    waited = (answered or time.perf_counter()) - complete
                    _count(scope, status_code, waited)
                    # Who it was, and why it was refused, was added on the way.
                    logger.info(
                        "request finished",
                        extra={
                            "method": scope["method"],
                            "route": route,
                            "status": status_code,
                            "duration_ms": round((time.perf_counter() - started) * 1000, 1),
                            **ids_in_path(scope),
                        },
                    )
