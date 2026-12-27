"""Persistence of notifications (Doc 03 §4.13)."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from uuid import UUID

from app.domain.notifications.enums import NotificationType
from app.domain.organizations.enums import Role


@dataclass(frozen=True, slots=True, kw_only=True)
class NewNotification:
    type: NotificationType
    # The record that it is about: a change of the status, a review, a question, an assignment,
    # or a blocker. One person hears of it only once.
    source_id: UUID
    # None: the complaint of the job.
    complaint_id: UUID | None = None
    work_order_id: UUID | None = None
    review_id: UUID | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class Told:
    """One person who was notified just now."""

    # Of the notification.
    id: UUID
    recipient_user_id: UUID
    complaint_id: UUID


@dataclass(frozen=True, slots=True, kw_only=True)
class NotificationRecord:
    id: UUID
    type: NotificationType
    role: Role
    complaint_id: UUID
    complaint_reference: str
    # Of a technician only while the job is theirs, or was until it was finished.
    work_order_id: UUID | None
    work_order_reference: str | None
    review_id: UUID | None
    created_at: datetime
    read_at: datetime | None
    # Only of a reminder of "Is it fixed?": when the complaint closes by itself.
    closes_at: datetime | None = None


class NotificationRepository(Protocol):
    """Writes for others, and reads only what belongs to the actor."""

    def add(self, new: NewNotification, *, only_to: UUID | None = None) -> Sequence[Told]:
        """For everybody of the role who can sign in: all admins, or all contacts of the
        customer account. ``only_to``: for this person, the technician of a job.

        The actor never gets one. A second one about the same record is left out. Returns only
        the new ones.
        """
        ...

    def page(
        self, *, only_unread: bool, after_id: UUID | None, limit: int
    ) -> Sequence[NotificationRecord]:
        """The newest first."""
        ...

    def count_unread(self) -> int: ...

    def mark_read(self, notification_id: UUID) -> None:
        """The first time counts."""
        ...

    def mark_read_up_to(self, notification_id: UUID) -> None:
        """This one, and everything that is older."""
        ...

    def switch_emails(self, *, enabled: bool) -> None:
        """For the actor, everywhere."""
        ...

    def delete_old(self, *, before: datetime, limit: int) -> int:
        """Of everybody in the organization. How many were deleted."""
        ...


class NotificationDirectory(Protocol):
    """Looks at all organizations, but gives out only their IDs."""

    def organizations_with_old(self, *, before: datetime) -> Sequence[UUID]: ...
