"""Error types shared by the domain, application, and infrastructure layers.

They carry a stable ``code`` and a message that is safe to show to a user. They
know nothing about HTTP: ``app/api/errors.py`` maps them to status codes
(Doc 02 §2.19, Doc 09 §7).
"""

from collections.abc import Mapping
from typing import ClassVar


class AppError(Exception):
    """Base for every expected error. ``message`` and ``details`` reach the client."""

    default_code: ClassVar[str] = "INTERNAL_ERROR"
    default_message: ClassVar[str] = "Something went wrong."

    def __init__(
        self,
        message: str | None = None,
        *,
        code: str | None = None,
        details: Mapping[str, object] | None = None,
    ) -> None:
        self.code = code or self.default_code
        self.message = message or self.default_message
        self.details = dict(details or {})
        super().__init__(self.message)


class InvalidInputError(AppError):
    """The input is well-formed but breaks a business rule."""

    default_code = "VALIDATION_FAILED"
    default_message = "Some of the information is not valid."


class AuthenticationRequiredError(AppError):
    default_code = "AUTHENTICATION_REQUIRED"
    default_message = "Sign in to continue."


class PermissionDeniedError(AppError):
    default_code = "PERMISSION_DENIED"
    default_message = "You do not have permission to do this."


class NotFoundError(AppError):
    """Absent, or in another organization. The two are never told apart (Doc 11 §4.4)."""

    default_code = "NOT_FOUND"
    default_message = "This item was not found."


class ConflictError(AppError):
    """The current state does not allow the operation."""

    default_code = "CONFLICT"
    default_message = "This conflicts with the current state. Refresh and try again."


class InvalidTransitionError(ConflictError):
    default_code = "INVALID_STATE_TRANSITION"
    default_message = "This action is not allowed in the current status."


class StaleVersionError(ConflictError):
    default_code = "STALE_VERSION"
    default_message = "Someone else changed this item. Refresh and try again."


class DuplicateResourceError(ConflictError):
    default_code = "DUPLICATE_RESOURCE"
    default_message = "This item already exists."


class InvalidReferenceError(ConflictError):
    default_code = "INVALID_REFERENCE"
    default_message = "A linked item does not exist or is still in use."


class IdempotencyKeyReusedError(ConflictError):
    default_code = "IDEMPOTENCY_KEY_REUSED"
    default_message = "This idempotency key was already used with different input."


class OperationInProgressError(ConflictError):
    default_code = "OPERATION_IN_PROGRESS"
    default_message = "The same request is still being processed."


class ServiceUnavailableError(AppError):
    default_code = "SERVICE_UNAVAILABLE"
    default_message = "The service is temporarily unavailable. Try again shortly."


class TenantScopeError(RuntimeError):
    """Code tried to write outside its organization. A bug, not a user error: it maps to 500."""
