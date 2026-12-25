"""Stops a request whose body is too large, before anybody has read it.

The framework reads a whole form before it looks who is calling. Without this limit, somebody
without an account could fill the disk of the server. Plain ASGI, like ``request_context.py``.

Every request may be as large as a CSV file and its form. Only the upload of a photo or file, and
the upload of a document, may be larger, so no other request grows with them.
"""

import re

from starlette.datastructures import Headers
from starlette.exceptions import HTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.api.errors import error_response
from app.domain.evidence.rules import MAX_FILE_BYTES as MAX_EVIDENCE_BYTES
from app.domain.knowledge.documents import MAX_FILE_BYTES as MAX_DOCUMENT_BYTES
from app.domain.setup.imports import MAX_FILE_BYTES

# The largest file, and the rest of the form around it.
_FORM = 100 * 1024
MAX_BODY_BYTES = MAX_FILE_BYTES + _FORM
MAX_UPLOAD_BYTES = MAX_EVIDENCE_BYTES + _FORM
MAX_DOCUMENT_BODY_BYTES = MAX_DOCUMENT_BYTES + _FORM
# Kept here, not taken from the routes, so this module needs nothing from them.
UPLOAD_PATHS = re.compile(r"/api/v1/(complaints|work-orders)/[^/]+/files")
DOCUMENT_PATHS = re.compile(r"/api/v1/knowledge/documents(/[^/]+/versions)?")


class BodyLimitMiddleware:
    def __init__(
        self,
        app: ASGIApp,
        *,
        limit: int = MAX_BODY_BYTES,
        upload_limit: int = MAX_UPLOAD_BYTES,
        document_limit: int = MAX_DOCUMENT_BODY_BYTES,
    ) -> None:
        self._app = app
        self._limit = limit
        self._upload_limit = upload_limit
        self._document_limit = document_limit

    def _limit_for(self, scope: Scope) -> int:
        if scope["method"] == "POST":
            if UPLOAD_PATHS.fullmatch(scope["path"]):
                return self._upload_limit
            if DOCUMENT_PATHS.fullmatch(scope["path"]):
                return self._document_limit
        return self._limit

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return
        limit = self._limit_for(scope)
        announced = Headers(scope=scope).get("content-length", "")
        if announced.isdigit() and int(announced) > limit:
            refusal = error_response(413, "PAYLOAD_TOO_LARGE", "The request is too large.")
            await refusal(scope, receive, send)
            return

        received = 0

        async def receive_within_limit() -> Message:
            # A request can also come in pieces, without saying its size.
            nonlocal received
            message = await receive()
            received += len(message.get("body", b""))
            if received > limit:
                raise HTTPException(413)
            return message

        await self._app(scope, receive_within_limit, send)
