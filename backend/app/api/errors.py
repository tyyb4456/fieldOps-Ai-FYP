"""Maps errors to the response contract in Doc 09 §7. Nothing internal reaches the client."""

import logging
from collections.abc import Mapping, Sequence

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError
from starlette.exceptions import HTTPException

from app.common.exceptions import (
    AppError,
    AuthenticationRequiredError,
    ConflictError,
    FileTooLargeError,
    FileTypeNotAllowedError,
    InvalidInputError,
    NotFoundError,
    OrganizationRequiredError,
    PermissionDeniedError,
    RateLimitedError,
    ServiceUnavailableError,
)
from app.infrastructure.observability.context import add_log_fields, current_request_id
from app.infrastructure.observability.outages import Outage

logger = logging.getLogger(__name__)

# Every request has its line with the 503 besides. Other services have lines of their own.
DATABASE = Outage(logger, "requests get no answer from the database", "the database is back")

# First match wins; subclasses inherit their parent's status.
_STATUS_BY_ERROR: tuple[tuple[type[AppError], int], ...] = (
    (InvalidInputError, 422),
    (OrganizationRequiredError, 400),
    (AuthenticationRequiredError, 401),
    (PermissionDeniedError, 403),
    (NotFoundError, 404),
    (ConflictError, 409),
    (FileTooLargeError, 413),
    (FileTypeNotAllowedError, 415),
    (RateLimitedError, 429),
    (ServiceUnavailableError, 503),
)

VERY_BUSY = "VERY_BUSY"
_HTTP_ERRORS: dict[int, tuple[str, str]] = {
    400: ("INVALID_REQUEST", "The request could not be read."),
    401: ("AUTHENTICATION_REQUIRED", "Sign in to continue."),
    403: ("PERMISSION_DENIED", "You do not have permission to do this."),
    404: ("NOT_FOUND", "This item was not found."),
    405: ("METHOD_NOT_ALLOWED", "This method is not allowed here."),
    413: ("PAYLOAD_TOO_LARGE", "The request is too large."),
    415: ("UNSUPPORTED_MEDIA_TYPE", "This content type is not supported."),
    429: ("RATE_LIMITED", "Too many requests. Try again shortly."),
    # From ``WaitingLineMiddleware``. What cannot be reached is a ``ServiceUnavailableError``.
    503: (VERY_BUSY, "Many people are using the app right now. Try again in a moment."),
}


def status_for(error: AppError) -> int:
    for error_type, status in _STATUS_BY_ERROR:
        if isinstance(error, error_type):
            return status
    return 500


def error_response(
    status: int,
    code: str,
    message: str,
    details: Mapping[str, object] | None = None,
    headers: Mapping[str, str] | None = None,
) -> JSONResponse:
    # For the line of the request. So refused attempts can be counted by their code.
    add_log_fields(error_code=code)
    return JSONResponse(
        status_code=status,
        content={
            "error": {
                "code": code,
                "message": message,
                "details": dict(details or {}),
                "request_id": current_request_id(),
            }
        },
        headers=headers,
    )


def unexpected_error_response() -> JSONResponse:
    return error_response(500, "INTERNAL_ERROR", "Something went wrong.")


def _details(error: AppError) -> dict[str, object]:
    """Adds ``fields`` in the one shape that forms read, whatever the use case named."""
    details = dict(error.details)
    missing = details.get("missing_fields")
    named = missing or details.pop("fields", None) or [details.pop("field", None)]
    problem = "This is required." if missing else error.message
    if isinstance(named, list | tuple) and all(isinstance(name, str) for name in named):
        details["fields"] = [{"field": name, "problem": problem} for name in named]
    return details


async def _handle_app_error(_: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, AppError)  # noqa: S101 - registered for AppError only
    status = status_for(exc)
    if status == 503:
        if isinstance(exc.__cause__, SQLAlchemyError):
            DATABASE.failed(exc.__cause__)
    elif status >= 500:
        logger.error("request failed", extra={"error_code": exc.code}, exc_info=exc)
    if status == 500:
        return unexpected_error_response()
    details = _details(exc)
    seconds = details.get("retry_after_seconds")
    headers = None if seconds is None else {"Retry-After": str(seconds)}
    return error_response(status, exc.code, exc.message, details, headers)


def _field_name(location: Sequence[object]) -> str:
    """A field of the body is named as it was sent. Others start with ``query`` or ``header``."""
    parts = [str(part) for part in location]
    return ".".join(parts[1:] if parts[0] == "body" and len(parts) > 1 else parts)


async def _handle_validation_error(_: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, RequestValidationError)  # noqa: S101
    errors = exc.errors()
    if any(error["type"] == "json_invalid" for error in errors):
        code, message = _HTTP_ERRORS[400]
        return error_response(400, code, message)
    # Pydantic's "input" and "ctx" are left out: they repeat what the client sent.
    fields = [{"field": _field_name(error["loc"]), "problem": error["msg"]} for error in errors]
    if any(error["type"] == "extra_forbidden" for error in errors):
        # For example an organization_id, which never comes from the client (Doc 09 §26.1).
        code, message = _HTTP_ERRORS[400]
        return error_response(400, code, message, {"fields": fields})
    return error_response(
        422, "VALIDATION_FAILED", "Some of the information is not valid.", {"fields": fields}
    )


def http_error_response(exc: HTTPException) -> JSONResponse:
    code, message = _HTTP_ERRORS.get(exc.status_code, ("REQUEST_FAILED", "The request failed."))
    seconds = (exc.headers or {}).get("Retry-After")
    details = None if seconds is None else {"retry_after_seconds": int(seconds)}
    return error_response(exc.status_code, code, message, details, headers=exc.headers)


async def _handle_http_exception(_: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, HTTPException)  # noqa: S101
    return http_error_response(exc)


def register_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(AppError, _handle_app_error)
    app.add_exception_handler(RequestValidationError, _handle_validation_error)
    app.add_exception_handler(HTTPException, _handle_http_exception)
