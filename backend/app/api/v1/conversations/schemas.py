"""The contract of Doc 09 §8."""

from datetime import datetime
from typing import Annotated, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.application.conversations.ports import ConversationRecord, MessageRecord
from app.domain.conversations.enums import (
    ConversationPurpose,
    ConversationScope,
    ConversationStatus,
    MessageType,
)
from app.domain.conversations.rules import ConversationAction
from app.domain.organizations.enums import Role


class ConversationOpen(BaseModel):
    """Unknown fields are refused, so nobody can believe that a sent organization, owner, or
    tool had an effect."""

    model_config = ConfigDict(extra="forbid")

    scope: ConversationScope = Field(
        description="Customers: `complaint`. Technicians: `work_order` and `general`. Admins:"
        " `complaint` and `general`. `knowledge` is not possible yet."
    )
    area: Role | None = Field(
        default=None,
        description="In which of their roles the person is working. People with several roles"
        " must say it. It gives no role to anybody.",
    )
    purpose: ConversationPurpose | None = Field(
        default=None, description="A label for the app. It gives no access."
    )
    complaint_id: UUID | None = Field(
        default=None,
        description="Finds the conversation about this complaint again. A customer leaves it out"
        " for a new problem.",
    )
    work_order_id: UUID | None = Field(
        default=None, description="Finds the conversation about this job again."
    )
    asset_id: UUID | None = Field(
        default=None, description="Only for a new problem: the customer's own equipment."
    )


class ConversationRename(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: Annotated[str, Field(max_length=1000)] | None = Field(
        description="At most 100 characters. `null`: the automatic name again."
    )
    expected_version: Annotated[int, Field(ge=1)]


class ConversationOut(BaseModel):
    conversation_id: UUID
    scope: ConversationScope
    purpose: ConversationPurpose | None
    area: Role = Field(description="The role in which the person opened it.")
    title: str
    status: ConversationStatus
    linked_complaint_id: UUID | None
    linked_complaint_reference: str | None
    linked_work_order_id: UUID | None
    linked_work_order_reference: str | None
    linked_asset_id: UUID | None
    last_message_preview: str | None
    last_activity_at: datetime
    created_at: datetime
    version: int
    allowed_actions: list[ConversationAction] = Field(
        description="What this person can do now. Empty when it can only be read, because the"
        " job is no longer the technician's."
    )

    @classmethod
    def of(cls, record: ConversationRecord) -> Self:
        return cls(
            conversation_id=record.id,
            scope=record.scope,
            purpose=record.purpose,
            area=record.role,
            title=record.title,
            status=record.status,
            linked_complaint_id=record.complaint_id,
            linked_complaint_reference=record.complaint_reference,
            linked_work_order_id=record.work_order_id,
            linked_work_order_reference=record.work_order_reference,
            linked_asset_id=record.asset_id,
            last_message_preview=record.preview,
            last_activity_at=record.last_activity_at,
            created_at=record.created_at,
            version=record.version,
            allowed_actions=list(record.allowed_actions),
        )


class ConversationPage(BaseModel):
    items: list[ConversationOut]
    next_cursor: str | None


class MessageOut(BaseModel):
    message_id: UUID
    type: MessageType
    content: str
    created_at: datetime

    @classmethod
    def of(cls, record: MessageRecord) -> Self:
        return cls(
            message_id=record.id,
            type=record.type,
            content=record.content,
            created_at=record.created_at,
        )


class MessagePage(BaseModel):
    items: list[MessageOut] = Field(description="Always the oldest first.")
    next_cursor: str | None = Field(
        description="Leads to the messages before these. Always `null` with `after_message_id`."
    )
    has_newer: bool = Field(
        description="Only with `after_message_id`: ask again with the last message of this page."
    )
