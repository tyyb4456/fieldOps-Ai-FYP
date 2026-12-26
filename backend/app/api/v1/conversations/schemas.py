"""The contract of Doc 09 §8."""

from collections.abc import Sequence
from datetime import datetime
from typing import Annotated, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.api.v1.conversations.cards import Card, PinnedCardOut, card_out
from app.api.v1.knowledge.sources import SourceOut
from app.application.conversations.card_views import CardView
from app.application.conversations.ports import ConversationRecord, MessageRecord, ToolCall
from app.application.conversations.read import OpenedConversation
from app.application.conversations.run_ports import RunRecord
from app.domain.conversations.enums import (
    ConversationPurpose,
    ConversationScope,
    ConversationStatus,
    MessageType,
    RunError,
    RunOutcome,
    RunStatus,
    ToolStatus,
)
from app.domain.conversations.rules import ConversationAction
from app.domain.conversations.runs import RunAction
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


class RunOut(BaseModel):
    """One try to answer a message."""

    run_id: UUID
    user_message_id: UUID = Field(description="The message that it answers.")
    message_id: UUID = Field(description="The ID that the answer has, or will have.")
    status: RunStatus
    error_code: RunError | None
    created_at: datetime
    allowed_actions: list[RunAction] = Field(
        description="`cancel` while it is active. `retry` when the answer is not complete."
    )

    @classmethod
    def of(cls, record: RunRecord, actions: Sequence[RunAction]) -> Self:
        return cls(
            run_id=record.id,
            user_message_id=record.user_message_id,
            message_id=record.answer_message_id,
            status=record.status,
            error_code=record.error_code,
            created_at=record.created_at,
            allowed_actions=list(actions),
        )


class ConversationDetails(ConversationOut):
    newest_run: RunOut | None = Field(
        description="While it is `queued` or `running`, an answer is being written: follow its"
        " events. Until then `send_message` is not among the allowed actions."
    )
    pinned_cards: list[PinnedCardOut] = Field(
        description="Only for an admin, in a chat about a complaint: what waits for a decision"
        " now, oldest first. They are not messages."
    )

    @classmethod
    def opened(cls, opened: OpenedConversation) -> Self:
        run = opened.newest_run
        shown = ConversationOut.of(opened.conversation).model_dump(exclude={"allowed_actions"})
        return cls(
            **shown,
            allowed_actions=list(opened.allowed_actions),
            newest_run=None if run is None else RunOut.of(run, opened.run_actions),
            pinned_cards=[PinnedCardOut.of(review) for review in opened.pinned],
        )


class MessageSend(BaseModel):
    """Only the text. Who is writing, and with which rights, is known from the session."""

    model_config = ConfigDict(extra="forbid")

    message: Annotated[str, Field(max_length=20_000)] = Field(
        description="At most 4,000 characters, as plain text."
    )


class ActionConfirm(BaseModel):
    """What will be saved is on the card already, so it cannot be sent."""

    model_config = ConfigDict(extra="forbid")

    expected_version: Annotated[int, Field(ge=1)] | None = Field(
        default=None,
        description="The `version` that the card has shown. Required, except for"
        " `create_complaint`, which has none.",
    )
    seen_similar_complaint_ids: Annotated[list[UUID], Field(max_length=20)] = Field(
        default_factory=list,
        description="Only for `create_complaint`: the `similar_complaints` that the card has"
        " shown. The click says that this is another problem than these.",
    )
    customer_account_id: UUID | None = Field(
        default=None, description="Only when the card has `asks_for_account`."
    )


class ConversationPage(BaseModel):
    items: list[ConversationOut]
    next_cursor: str | None


class ToolCallOut(BaseModel):
    tool_call_id: UUID
    tool_name: str
    status: ToolStatus

    @classmethod
    def of(cls, record: ToolCall) -> Self:
        return cls(tool_call_id=record.id, tool_name=record.name, status=record.status)


class MessageOut(BaseModel):
    message_id: UUID
    type: MessageType
    content: str = Field(
        description="Plain text. Empty when an answer ended before its first word. Of a card,"
        " its title."
    )
    created_at: datetime
    run_id: UUID | None = Field(description="Only for an answer.")
    outcome: RunOutcome | None = Field(
        description="How the answer ended. Only `completed` is a whole answer."
    )
    tool_calls: list[ToolCallOut]
    card: Card | None = Field(
        description="Only for a card: what it shows, as it is now. A later request can show"
        " something else."
    )
    sources: list[SourceOut] | None = Field(
        description="What an answer is based on. `null`: no document was found for it. Empty:"
        " documents were found, and the answer names none of them."
    )

    @classmethod
    def of(cls, record: MessageRecord, card: CardView | None = None) -> Self:
        return cls(
            message_id=record.id,
            type=record.type,
            content=record.content,
            created_at=record.created_at,
            run_id=record.run_id,
            outcome=record.outcome,
            tool_calls=[ToolCallOut.of(tool) for tool in record.tool_calls],
            card=None if card is None else card_out(card),
            sources=None
            if record.sources is None
            else [SourceOut.of(one) for one in record.sources],
        )


class MessagePage(BaseModel):
    items: list[MessageOut] = Field(description="Always the oldest first.")
    next_cursor: str | None = Field(
        description="Leads to the messages before these. Always `null` with `after_message_id`."
    )
    has_newer: bool = Field(
        description="Only with `after_message_id`: ask again with the last message of this page."
    )
