"""What the conversation use cases need from the database (Doc 03 §4.4)."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from uuid import UUID

from app.application.knowledge.sources import ShownSource, Source
from app.domain.conversations.enums import (
    CardType,
    ConversationPurpose,
    ConversationScope,
    ConversationStatus,
    MessageType,
    RunOutcome,
    ToolStatus,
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
    # The start of the first and of the last message, at least as much as is shown of them.
    first_message: str | None
    last_message: str | None
    # False when the person can no longer reach what it is about.
    writable: bool

    @property
    def title(self) -> str:
        return shown_title(
            self.own_title,
            complaint_reference=self.complaint_reference,
            work_order_reference=self.work_order_reference,
            first_message=self.first_message,
        )

    @property
    def preview(self) -> str | None:
        return preview(self.last_message)

    @property
    def allowed_actions(self) -> tuple[ConversationAction, ...]:
        return conversation_actions(self.status, writable=self.writable)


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
    # In the title, or in the reference of the complaint or job.
    text: str | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class ToolCall:
    """Only which tool it was, and how it ended. Never what it found."""

    id: UUID
    name: str
    status: ToolStatus


@dataclass(frozen=True, slots=True, kw_only=True)
class CardLink:
    """What a card shows: exactly one of the four."""

    type: CardType
    information_request_id: UUID | None = None
    # A change of the status of the complaint.
    status_history_id: UUID | None = None
    # The customer's request to cancel.
    approval_request_id: UUID | None = None
    # What the assistant has prepared.
    prepared_action_id: UUID | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class MessageRecord:
    id: UUID
    type: MessageType
    # Text of a person or a model. It is data, never an instruction.
    content: str
    created_at: datetime
    # Only for an answer.
    run_id: UUID | None = None
    outcome: RunOutcome | None = None
    tool_calls: Sequence[ToolCall] = ()
    card: CardLink | None = None
    # None: no document was found for it. Empty: some were, and it names none of them.
    sources: tuple[ShownSource, ...] | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class NewMessage:
    id: UUID
    type: MessageType
    content: str
    # Only for a message of a person.
    sender_user_id: UUID | None = None
    run_id: UUID | None = None
    outcome: RunOutcome | None = None
    card: CardLink | None = None
    sources: tuple[Source, ...] | None = None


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

    def link(self, conversation_id: UUID, complaint_id: UUID, account_id: UUID) -> None:
        """The problem that was reported in it. Only once, and never changed afterwards: a second
        one raises ``ConflictError``. From then on only members of this account see the
        conversation, whatever it was opened for. ``lock`` it first."""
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

    def message(self, conversation_id: UUID, message_id: UUID) -> MessageRecord:
        """Raises ``NotFoundError``, also for a message of another conversation."""
        ...

    def lock(self, conversation_id: UUID) -> None:
        """Until the end of the transaction, nobody else adds a message or a run to it. A ``get``
        afterwards returns what it is now.

        This and ``add_message`` do not check whose conversation it is.
        """
        ...

    def lock_for_card(
        self,
        role: Role,
        *,
        complaint_id: UUID | None = None,
        work_order_id: UUID | None = None,
        user_id: UUID | None = None,
    ) -> Sequence[UUID]:
        """The active conversations of other people about this complaint or job, locked. Give one
        of the two, and ``user_id`` for only this person. Use it for nothing but a card: it does
        not check whose they are. The caller has locked the complaint first, as everywhere."""
        ...

    def add_message(self, conversation_id: UUID, new: NewMessage) -> None:
        """At the end, and the conversation becomes the last used one. Its version stays, so a
        person can give it a name while an answer arrives. ``lock`` it first."""
        ...
