"""Maps errors to the response contract in Doc 09 §7. Nothing internal reaches the client."""

import logging
from collections.abc import Mapping

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

from app.common.exceptions import (
    AppError,
    AuthenticationRequiredError,
    ConflictError,
    InvalidInputError,
    NotFoundError,
    OrganizationRequiredError,
    PermissionDeniedError,
    ServiceUnavailableError,
)
from app.infrastructure.observability.context import current_request_id

logger = logging.getLogger(__name__)

# First match wins; subclasses inherit their parent's status.
_STATUS_BY_ERROR: tuple[tuple[type[AppError], int], ...] = (
    (InvalidInputError, 422),
    (OrganizationRequiredError, 400),
    (AuthenticationRequiredError, 401),
    (PermissionDeniedError, 403),
    (NotFoundError, 404),
    (ConflictError, 409),
    (ServiceUnavailableError, 503),
)

_HTTP_ERRORS: dict[int, tuple[str, str]] = {
    400: ("INVALID_REQUEST", "The request could not be read."),
    401: ("AUTHENTICATION_REQUIRED", "Sign in to continue."),
    403: ("PERMISSION_DENIED", "You do not have permission to do this."),
    404: ("NOT_FOUND", "This item was not found."),
    405: ("METHOD_NOT_ALLOWED", "This method is not allowed here."),
    413: ("PAYLOAD_TOO_LARGE", "The request is too large."),
    415: ("UNSUPPORTED_MEDIA_TYPE", "This content type is not supported."),
    429: ("RATE_LIMITED", "Too many requests. Try again shortly."),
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


async def _handle_app_error(_: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, AppError)  # noqa: S101 - registered for AppError only
    status = status_for(exc)
    if status >= 500:
        logger.error("request failed", extra={"error_code": exc.code}, exc_info=exc)
    else:
        logger.info("request refused", extra={"error_code": exc.code, "status": status})
    if status == 500:
        return unexpected_error_response()
    return error_response(status, exc.code, exc.message, exc.details)


async def _handle_validation_error(_: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, RequestValidationError)  # noqa: S101
    errors = exc.errors()
    if any(error["type"] == "json_invalid" for error in errors):
        code, message = _HTTP_ERRORS[400]
        return error_response(400, code, message)
    # Pydantic's "input" and "ctx" are left out: they repeat what the client sent.
    fields = [
        {"field": ".".join(str(part) for part in error["loc"]), "problem": error["msg"]}
        for error in errors
    ]
    if any(error["type"] == "extra_forbidden" for error in errors):
        # For example an organization_id, which never comes from the client (Doc 09 §26.1).
        code, message = _HTTP_ERRORS[400]
        return error_response(400, code, message, {"fields": fields})
    return error_response(
        422, "VALIDATION_FAILED", "Some of the information is not valid.", {"fields": fields}
    )


async def _handle_http_exception(_: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, HTTPException)  # noqa: S101
    code, message = _HTTP_ERRORS.get(exc.status_code, ("REQUEST_FAILED", "The request failed."))
    return error_response(exc.status_code, code, message, headers=exc.headers)


def register_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(AppError, _handle_app_error)
    app.add_exception_handler(RequestValidationError, _handle_validation_error)
    app.add_exception_handler(HTTPException, _handle_http_exception)
