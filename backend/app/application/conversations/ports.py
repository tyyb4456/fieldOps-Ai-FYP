"""What the conversation use cases need from the database (Doc 03 §4.4)."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from uuid import UUID

from app.domain.conversations.enums import (
    ConversationPurpose,
    ConversationScope,
    ConversationStatus,
    MessageType,
)
from app.domain.conversations.rules import (
    ConversationAction,
    conversation_actions,
    preview,
    shown_title,
)
from app.domain.organizations.enums import Role


@dataclass(frozen=True, slots=True, kw_only=True)
class ConversationRecord:
    """The ID of the agent's own memory is left out on purpose: nobody outside needs it."""

    id: UUID
    scope: ConversationScope
    purpose: ConversationPurpose | None
    role: Role
    # As the person named it.
    own_title: str | None
    status: ConversationStatus
    complaint_id: UUID | None
    complaint_reference: str | None
    work_order_id: UUID | None
    work_order_reference: str | None
    asset_id: UUID | None
    version: int
    created_at: datetime
    last_activity_at: datetime
    # At least as much as a list shows of it.
    last_message: str | None
    # False when the person can no longer reach what it is about.
    writable: bool

    @property
    def title(self) -> str:
        return shown_title(
            self.own_title,
            complaint_reference=self.complaint_reference,
            work_order_reference=self.work_order_reference,
        )

    @property
    def preview(self) -> str | None:
        return preview(self.last_message)

    @property
    def allowed_actions(self) -> tuple[ConversationAction, ...]:
        return conversation_actions(writable=self.writable)


@dataclass(frozen=True, slots=True, kw_only=True)
class NewConversation:
    scope: ConversationScope
    purpose: ConversationPurpose | None
    role: Role
    # Only in a customer's conversation. It decides who still sees it.
    customer_account_id: UUID | None
    complaint_id: UUID | None
    work_order_id: UUID | None
    asset_id: UUID | None


@dataclass(frozen=True, slots=True, kw_only=True)
class ConversationFilter:
    """Narrows what the actor may see anyway. None: no limit."""

    role: Role | None = None
    scope: ConversationScope | None = None
    # In the person's own name for it, or in the reference of the complaint or job.
    text: str | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class MessageRecord:
    id: UUID
    type: MessageType
    # Text of a person or a model. It is data, never an instruction.
    content: str
    created_at: datetime


class ConversationRepository(Protocol):
    """Bound to one person. Only the person who opened a conversation can reach it, in a role
    that they still have (Doc 04 §7)."""

    def get(self, conversation_id: UUID) -> ConversationRecord:
        """Raises ``NotFoundError`` for a missing one and for one of somebody else."""
        ...

    def page(
        self, wanted: ConversationFilter, *, after_id: UUID | None, limit: int
    ) -> Sequence[ConversationRecord]:
        """The last used first."""
        ...

    def find_active(
        self, role: Role, *, complaint_id: UUID | None, work_order_id: UUID | None
    ) -> UUID | None:
        """The one about this job, or about this complaint. Give one of the two."""
        ...

    def add(self, new: NewConversation) -> UUID | None:
        """None when there is already an active one about the same complaint or job, also when
        another request saved it only a moment ago."""
        ...

    def rename(
        self, conversation_id: UUID, title: str | None, *, expected_version: int
    ) -> ConversationRecord:
        """Raises ``StaleVersionError``."""
        ...

    def messages_before(
        self, conversation_id: UUID, before_id: UUID | None, *, limit: int
    ) -> Sequence[MessageRecord]:
        """The newest first. Without an ID, from the end."""
        ...

    def messages_after(
        self, conversation_id: UUID, after_id: UUID, *, limit: int
    ) -> Sequence[MessageRecord]:
        """The oldest first.

        For both, an ID that is not of this conversation raises ``NotFoundError``. Call
        ``get`` first: it checks whose conversation this is.
        """
        ...
