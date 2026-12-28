"""What sending emails needs from the infrastructure (Doc 08 §14.4)."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from uuid import UUID

from app.application.paging import Page
from app.domain.notifications.emails import EmailFacts
from app.domain.notifications.enums import EmailSkip, EmailStatus, NotificationType
from app.domain.organizations.enums import Role


@dataclass(frozen=True, slots=True, kw_only=True)
class EmailMessage:
    to: str
    subject: str
    text: str
    html: str


class EmailSender(Protocol):
    def send(self, message: EmailMessage, *, key: str) -> str | None:
        """The ID of the provider, if it gave one. With the same key the same message goes out
        only once, also when nobody knows how the first attempt ended.

        ``EmailRefusedError``: it can never work. ``UnclearOutcomeError``: it may have been sent.
        ``PostponedError``: not sent, and the provider says when to come back. Any other
        ``ServiceUnavailableError``: not sent, and later it may work.
        """
        ...


@dataclass(frozen=True, slots=True, kw_only=True)
class ComplaintForEmail:
    """Whom an email about it is for. Never what it says."""

    reported_by_user_id: UUID
    safety_risk: bool


@dataclass(frozen=True, slots=True, kw_only=True)
class EmailRecord:
    id: UUID
    status: EmailStatus
    # Why it was skipped or has failed.
    reason: str | None
    # How often an admin asked for it again. A part of the key for the provider.
    send_number: int
    # When it was asked for the last time, by the change or by an admin.
    requested_at: datetime
    # Since when it may have been sent without our knowledge.
    unclear_since: datetime | None
    claimed_by: str | None
    claimed_until: datetime | None


@dataclass(frozen=True, slots=True, kw_only=True)
class EmailContext:
    """What is needed to decide and to write, read at the moment of sending."""

    facts: EmailFacts
    address: str
    role: Role
    # Of the job for a technician, otherwise of the complaint.
    reference: str
    complaint_id: UUID
    # Of a technician only while the job is theirs.
    work_order_id: UUID | None
    review_id: UUID | None
    # Of the organization, for the date in a reminder.
    time_zone: str


@dataclass(frozen=True, slots=True, kw_only=True)
class FailedEmail:
    """For admins: neither the content nor the key."""

    id: UUID
    type: NotificationType
    recipient_name: str
    recipient_role: Role
    complaint_id: UUID
    complaint_reference: str
    failed_at: datetime
    error_class: str | None
    may_have_arrived: bool


class EmailRepository(Protocol):
    def about(self, complaint_id: UUID) -> ComplaintForEmail: ...

    def add(self, notification_id: UUID) -> UUID: ...

    def lock(self, email_id: UUID) -> EmailRecord: ...

    def context(self, email_id: UUID) -> EmailContext: ...

    def start_sending(self, email_id: UUID, *, claim: str, now: datetime, until: datetime) -> None:
        """From here on it may have been sent, until somebody says the opposite."""
        ...

    def stop_sending(self, email_id: UUID, *, unclear_since: datetime | None) -> None:
        """Nobody holds it any more, and it still waits."""
        ...

    def mark_sent(self, email_id: UUID, *, provider_id: str | None) -> None: ...

    def mark_failed(
        self, email_id: UUID, *, error_class: str, unclear_since: datetime | None
    ) -> None: ...

    def mark_skipped(self, email_id: UUID, reason: EmailSkip) -> None: ...

    def ask_again(self, email_id: UUID, *, new_key: bool) -> None:
        """``new_key``: whatever happened before, the provider sends it once more."""
        ...

    def failed(self, page: Page) -> Sequence[FailedEmail]:
        """The newest first."""
        ...

    def failed_count(self) -> int: ...


@dataclass(frozen=True, slots=True, kw_only=True)
class EmailRef:
    id: UUID
    organization_id: UUID


class EmailDirectory(Protocol):
    """Looks at all organizations, but gives out only IDs."""

    def forgotten(self, *, before: datetime, limit: int) -> Sequence[EmailRef]:
        """Waiting to be sent since ``before``, and no event will send them."""
        ...
