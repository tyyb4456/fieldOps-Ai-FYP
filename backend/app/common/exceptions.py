"""Error types shared by the domain, application, and infrastructure layers.

They carry a stable ``code`` and a message that is safe to show to a user. They
know nothing about HTTP: ``app/api/errors.py`` maps them to status codes
(Doc 02 §2.19, Doc 09 §7).
"""

from collections.abc import Mapping
from datetime import timedelta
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


class MissingFieldsError(InvalidInputError):
    """``details.missing_fields`` lists the questions without an answer."""

    default_code = "MISSING_FIELDS"
    default_message = "Some answers are missing."


class ImportFileInvalidError(InvalidInputError):
    """The file cannot be read as a whole. ``details.reason`` says why."""

    default_code = "IMPORT_FILE_INVALID"
    default_message = "This file cannot be imported."


class FileTooLargeError(AppError):
    default_code = "PAYLOAD_TOO_LARGE"
    default_message = "This file is too large."


class FileTypeNotAllowedError(AppError):
    default_code = "UNSUPPORTED_MEDIA_TYPE"
    default_message = "This type of file is not possible here."


class OrganizationRequiredError(AppError):
    """The person belongs to several organizations and did not say which one to use."""

    default_code = "ORGANIZATION_REQUIRED"
    default_message = "Choose an organization first."


class AuthenticationRequiredError(AppError):
    default_code = "AUTHENTICATION_REQUIRED"
    default_message = "Sign in to continue."


class PermissionDeniedError(AppError):
    default_code = "PERMISSION_DENIED"
    default_message = "You do not have permission to do this."


class AccountNotProvisionedError(PermissionDeniedError):
    """Signed in with Clerk, but not invited.

    The message never says whether an email address has an account or an
    invitation (Doc 11 §9.3).
    """

    default_code = "ACCOUNT_NOT_PROVISIONED"
    default_message = "This account has not been set up. Ask your administrator for an invitation."


class AccountDisabledError(PermissionDeniedError):
    default_code = "ACCOUNT_DISABLED"
    default_message = "This account has been disabled."


class OrganizationAccessDeniedError(PermissionDeniedError):
    """The same for an unknown organization and for one the person is not an active member of."""

    default_code = "ORGANIZATION_ACCESS_DENIED"
    default_message = "You do not have access to this organization."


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


class ComplaintStateError(InvalidTransitionError):
    """``details.current_status`` is the status that does not allow it."""

    default_code = "COMPLAINT_STATE_CONFLICT"
    default_message = "The complaint's current status does not allow this."


class WorkOrderStateError(InvalidTransitionError):
    """``details.current_status`` is the status that does not allow it."""

    default_code = "WORK_ORDER_STATE_CONFLICT"
    default_message = "The work order's current status does not allow this."


class AlreadyBlockedError(InvalidTransitionError):
    """A job has at most one open blocker."""

    default_code = "ALREADY_BLOCKED"
    default_message = "It was already reported that this job cannot go on."


class BlockerNotOpenError(InvalidTransitionError):
    default_code = "BLOCKER_NOT_OPEN"
    default_message = "This has ended already."


class ReportNotFixedError(InvalidTransitionError):
    default_code = "REPORT_NOT_FIXED"
    default_message = (
        "The technician reports that the problem is not fixed. Request changes or release"
        " the technician."
    )


class ReopenWindowClosedError(InvalidTransitionError):
    """``details.hint`` says what still works: a new complaint that follows up this one."""

    default_code = "REOPEN_WINDOW_CLOSED"
    default_message = "The time to reopen this complaint has ended. Report a new one instead."


class CancellationAlreadyRequestedError(InvalidTransitionError):
    """``details.review_id`` is the request that still waits for an admin."""

    default_code = "CANCELLATION_ALREADY_REQUESTED"
    default_message = "You already asked to cancel this complaint. An admin will decide."


class ReviewNotPendingError(InvalidTransitionError):
    default_code = "REVIEW_NOT_PENDING"
    default_message = "This review was already decided or closed."


class ManualSelectionRequiredError(InvalidTransitionError):
    """After 3 rejections the admin chooses a technician; the review offers no rejection."""

    default_code = "MANUAL_SELECTION_REQUIRED"
    default_message = "Choose a technician for this job. It cannot be rejected again."


class InformationRequestNotOpenError(InvalidTransitionError):
    default_code = "INFORMATION_REQUEST_NOT_OPEN"
    default_message = "This question was already answered or closed."


class PossibleDuplicateError(ConflictError):
    """Nothing was created. ``details.candidates`` lists the similar complaints."""

    default_code = "POSSIBLE_DUPLICATE"
    default_message = "A similar complaint already exists."


class StaleVersionError(ConflictError):
    default_code = "STALE_VERSION"
    default_message = "Someone else changed this item. Refresh and try again."


class DuplicateResourceError(ConflictError):
    default_code = "DUPLICATE_RESOURCE"
    default_message = "This item already exists."


class DuplicateDocumentError(DuplicateResourceError):
    """The same file is in the knowledge base already. ``details.document_id`` says where."""

    default_code = "DUPLICATE_DOCUMENT"
    default_message = "This file was uploaded before."


class WarningsNotAcceptedError(ConflictError):
    """``details.warnings`` says what the person has to confirm first."""

    default_code = "WARNINGS_NOT_ACCEPTED"
    default_message = "Not all of the text was read well. Look at it, and confirm it."


class CodeInUseError(DuplicateResourceError):
    """A code, or an employee, account, or asset reference. ``details.field`` says which."""

    default_code = "CODE_IN_USE"
    default_message = "This reference is already in use."


class LastActiveAdminError(ConflictError):
    default_code = "LAST_ACTIVE_ADMIN"
    default_message = "The organization needs at least one active admin."


class TechnicianHasOpenAssignmentsError(ConflictError):
    default_code = "TECHNICIAN_HAS_OPEN_ASSIGNMENTS"
    default_message = "Reassign this technician's open work orders first."


class TechnicianNotEligibleError(ConflictError):
    """``details.reasons`` says why, as in the list of the assignment review."""

    default_code = "TECHNICIAN_NOT_ELIGIBLE"
    default_message = "This technician cannot take the job."


class InvitationNotOpenError(ConflictError):
    default_code = "INVITATION_NOT_OPEN"
    default_message = "This invitation is no longer open."


class EmailNotFailedError(ConflictError):
    """Only one that failed can be sent again."""

    default_code = "EMAIL_NOT_FAILED"
    default_message = "This email does not need to be sent again."


class ImportNotValidatedError(ConflictError):
    """``details.current_status`` is the status that does not allow it."""

    default_code = "IMPORT_NOT_VALIDATED"
    default_message = "This import cannot be applied now."


class ImportInProgressError(ConflictError):
    default_code = "IMPORT_IN_PROGRESS"
    default_message = "Another import of this type is being applied. Try again when it is done."


class ChangedSincePreviewError(ConflictError):
    """Somebody changed the record after the import was checked, so nothing is overwritten."""

    default_code = "CHANGED_SINCE_PREVIEW"
    default_message = "This was changed after the file was checked. Upload the row again."


class InvalidReferenceError(ConflictError):
    default_code = "INVALID_REFERENCE"
    default_message = "A linked item does not exist or is still in use."


class FileLimitReachedError(ConflictError):
    """A complaint has as many photos and files as it may have. ``details.limit`` is how many."""

    default_code = "FILE_LIMIT_REACHED"
    default_message = "There are already as many photos and files as possible."


class FileNotReadyError(ConflictError):
    """A file that people see in a list, but that did not pass the virus scan, or not yet."""

    default_code = "FILE_NOT_READY"
    default_message = "This file is still being checked. Try again in a moment."


class UploadExpiredError(ConflictError):
    """An upload broke off and was deleted since. The file has to be sent again, with a new key."""

    default_code = "UPLOAD_EXPIRED"
    default_message = "This upload took too long. Choose the file again."


class ConversationReadOnlyError(ConflictError):
    """What it is about can no longer be reached, for example a job that was taken away."""

    default_code = "CONVERSATION_READ_ONLY"
    default_message = "You can read this conversation, but not change it any more."


class RunInProgressError(ConflictError):
    """``details.run_id`` is the answer that is still being written."""

    default_code = "RUN_IN_PROGRESS"
    default_message = "Wait until the answer is finished, or stop it."


class RunNotRetryableError(ConflictError):
    """Only the newest answer can be tried again, and only if it is not complete."""

    default_code = "RUN_NOT_RETRYABLE"
    default_message = "This answer cannot be tried again."


class PreparedActionNotOpenError(ConflictError):
    """``details.current_status`` is how it ended. An expired one is still ``open`` there."""

    default_code = "PREPARED_ACTION_NOT_OPEN"
    default_message = "This card is not open any more. Nothing was changed."


class RunEventsExpiredError(ConflictError):
    """The steps of an old answer are deleted. The message itself is still there."""

    default_code = "RUN_EVENTS_EXPIRED"
    default_message = "This answer is older. Load the messages instead."


class IdempotencyKeyReusedError(ConflictError):
    default_code = "IDEMPOTENCY_KEY_REUSED"
    default_message = "This idempotency key was already used with different input."


class OperationInProgressError(ConflictError):
    default_code = "OPERATION_IN_PROGRESS"
    default_message = "The same request is still being processed."


class ServiceUnavailableError(AppError):
    default_code = "SERVICE_UNAVAILABLE"
    default_message = "The service is temporarily unavailable. Try again shortly."


class ChatUnavailableError(ServiceUnavailableError):
    """Nobody answers on this server. The app hides the chat then (``GET /me``)."""

    default_code = "CHAT_UNAVAILABLE"
    default_message = "The chat is not available now."


class PostponedError(ServiceUnavailableError):
    """It could not even be tried: a queue is down, or a provider says when to come back.

    Nothing is wrong with the work itself, so this never counts as a failed attempt.
    """

    def __init__(self, wait: timedelta) -> None:
        super().__init__()
        self.wait = wait


class WorkflowBusyError(ServiceUnavailableError):
    """Another worker advances this workflow now. Trying again later is right."""

    default_code = "WORKFLOW_BUSY"


class WorkflowLeaseLostError(ServiceUnavailableError):
    """This worker no longer holds the workflow's lease, so it must not write (Doc 06 §13).
    Whoever holds it now continues, and a later try finds out what is left."""

    default_code = "WORKFLOW_LEASE_LOST"


class RateLimitedError(AppError):
    """``app.application.limits`` makes them. ``details.remaining`` is how many more are possible
    now, and ``details.retry_after_seconds`` when to try again."""

    default_code = "RATE_LIMITED"
    default_message = "Too many requests. Try again later."


class IdentityProviderRejectedError(AppError):
    """Clerk refused a request, and the same request would be refused again."""

    default_code = "IDENTITY_PROVIDER_REJECTED"


class UnclearOutcomeError(ServiceUnavailableError):
    """A provider may have done what was asked, or not: its answer did not come."""


class EmailRefusedError(AppError):
    """The provider refused an email, and the same one would be refused again.

    ``details.error_class`` is the name of the error, never its text: that can hold an address.
    """

    default_code = "EMAIL_REFUSED"


class TenantScopeError(RuntimeError):
    """Code tried to write outside its organization. A bug, not a user error: it maps to 500."""
