"""Notifications as the app gets them. There is no text: the app makes it from the type."""

from datetime import datetime
from typing import Self
from uuid import UUID

from pydantic import BaseModel, Field

from app.application.notifications.ports import NotificationRecord
from app.domain.notifications.enums import NotificationType
from app.domain.organizations.enums import Role


class NotificationOut(BaseModel):
    """What to open: the review if there is one, then the job for a technician, and otherwise
    the complaint."""

    notification_id: UUID
    type: NotificationType
    area: Role = Field(description="The role in which the person hears of it.")
    complaint_id: UUID | None = Field(description="Not for a technician, who opens the job.")
    work_order_id: UUID | None = Field(
        description="Only for a technician. Empty when the job is not theirs any more."
    )
    review_id: UUID | None = Field(description="Only for an admin.")
    reference: str = Field(description="Of the job for a technician, otherwise of the complaint.")
    closes_at: datetime | None = Field(
        description="Only for a reminder of `Is it fixed?`: without an answer the complaint"
        " closes then."
    )
    created_at: datetime
    read_at: datetime | None

    @classmethod
    def of(cls, record: NotificationRecord) -> Self:
        for_technician = record.role is Role.TECHNICIAN
        return cls(
            notification_id=record.id,
            type=record.type,
            area=record.role,
            complaint_id=None if for_technician else record.complaint_id,
            work_order_id=record.work_order_id if for_technician else None,
            review_id=record.review_id,
            reference=(for_technician and record.work_order_reference)
            or record.complaint_reference,
            closes_at=record.closes_at,
            created_at=record.created_at,
            read_at=record.read_at,
        )


class NotificationPage(BaseModel):
    items: list[NotificationOut]
    next_cursor: str | None


class UnreadNotifications(BaseModel):
    unread: int


class ReadUpTo(BaseModel):
    model_config = {"extra": "forbid"}

    up_to: UUID = Field(description="The newest notification that the person saw.")
