"""Conversations and messages, limited to the person who opened them (Doc 04 §7).

A colleague of the same customer account does not see them, and neither does an admin. The role
of the conversation must be one that the person still has.
"""

from collections.abc import Iterable, Sequence
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (
    ColumnElement,
    Select,
    and_,
    case,
    false,
    func,
    null,
    or_,
    select,
    tuple_,
    update,
)
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.application.context import ActorContext
from app.application.conversations.ports import (
    CardLink,
    ConversationFilter,
    ConversationRecord,
    MessageRecord,
    NewConversation,
    NewMessage,
    ToolCall,
)
from app.application.knowledge.sources import Source
from app.common.exceptions import ConflictError, NotFoundError, StaleVersionError
from app.domain.conversations.enums import ConversationScope, ConversationStatus, MessageType
from app.domain.conversations.rules import PREVIEW_LENGTH
from app.domain.organizations.enums import Role
from app.infrastructure.database.models import (
    Complaint,
    Conversation,
    Message,
    ToolExecution,
    WorkOrder,
)
from app.infrastructure.repositories.base import TenantRepository
from app.infrastructure.repositories.knowledge_sources import shown_sources
from app.infrastructure.repositories.operations import assigned_to


def _about(*, complaint_id: UUID | None, work_order_id: UUID | None) -> ColumnElement[bool]:
    """The same conditions as the partial unique indexes."""
    if work_order_id is not None:
        return and_(
            Conversation.scope == ConversationScope.WORK_ORDER,
            Conversation.linked_work_order_id == work_order_id,
        )
    return and_(
        Conversation.scope == ConversationScope.COMPLAINT,
        Conversation.linked_complaint_id == complaint_id,
    )


class SqlConversationRepository:
    """Implements ``app.application.conversations.ports.ConversationRepository``."""

    def __init__(self, session: Session, actor: ActorContext) -> None:
        self._session = session
        self._actor = actor
        self._rows = TenantRepository(Conversation, session, actor.organization_id)
        self._messages = TenantRepository(Message, session, actor.organization_id)

    def _visible(self) -> Select[Conversation]:
        in_role: list[ColumnElement[bool]] = [false()]
        for role in self._actor.roles:
            allowed = Conversation.role_context == role
            if role is Role.CUSTOMER:
                # Who left a customer account no longer sees what was said about it. A
                # conversation about a new problem may have no account yet.
                allowed = and_(
                    allowed,
                    or_(
                        Conversation.customer_account_id.is_(None),
                        Conversation.customer_account_id.in_(self._actor.account_ids),
                    ),
                )
            in_role.append(allowed)
        return self._rows.query().where(
            Conversation.created_by_user_id == self._actor.user_id, or_(*in_role)
        )

    def _message_start(self, *conditions: ColumnElement[bool], order: Any) -> Any:
        """Of one message of each conversation. An answer that ended before its first word has
        no text to show."""
        return (
            # More than is shown, because line breaks and spaces are taken out later.
            select(func.substr(Message.content, 1, PREVIEW_LENGTH * 2))
            .where(
                Message.organization_id == self._actor.organization_id,
                Message.conversation_id == Conversation.id,
                Message.content != "",
                *conditions,
            )
            .order_by(order)
            .limit(1)
            .correlate(Conversation)
            .scalar_subquery()
        )

    def _first_message(self) -> Any:
        return self._message_start(Message.message_type == MessageType.USER, order=Message.sequence)

    def _records(self) -> Select[Any]:
        """With the references, and the first and the last message that a list shows."""
        organization_id = self._actor.organization_id
        own_jobs = select(WorkOrder.id).where(
            WorkOrder.organization_id == organization_id, assigned_to(self._actor)
        )
        writable = or_(
            Conversation.linked_work_order_id.is_(None),
            Conversation.linked_work_order_id.in_(own_jobs),
        )
        return (
            self._visible()
            .with_only_columns(
                Conversation,
                Complaint.reference,
                WorkOrder.reference,
                self._first_message(),
                self._message_start(order=Message.sequence.desc()),
                writable,
            )
            .outerjoin(
                Complaint,
                and_(
                    Complaint.organization_id == organization_id,
                    Complaint.id == Conversation.linked_complaint_id,
                ),
            )
            .outerjoin(
                WorkOrder,
                and_(
                    WorkOrder.organization_id == organization_id,
                    WorkOrder.id == Conversation.linked_work_order_id,
                ),
            )
        )

    def _read(self, statement: Select[Any]) -> Sequence[ConversationRecord]:
        return [
            ConversationRecord(
                id=row.id,
                scope=row.scope,
                purpose=row.purpose,
                role=row.role_context,
                own_title=row.title,
                status=row.status,
                complaint_id=row.linked_complaint_id,
                complaint_reference=complaint_reference,
                work_order_id=row.linked_work_order_id,
                work_order_reference=work_order_reference,
                asset_id=row.linked_asset_id,
                version=row.version,
                created_at=row.created_at,
                last_activity_at=row.last_activity_at,
                first_message=first_message,
                last_message=last_message,
                writable=writable,
            )
            for (
                row,
                complaint_reference,
                work_order_reference,
                first_message,
                last_message,
                writable,
            ) in self._session.execute(statement)
        ]

    def get(self, conversation_id: UUID) -> ConversationRecord:
        found = self._read(self._records().where(Conversation.id == conversation_id))
        if not found:
            raise NotFoundError()
        return found[0]

    def page(
        self, wanted: ConversationFilter, *, after_id: UUID | None, limit: int
    ) -> Sequence[ConversationRecord]:
        statement = self._records()
        if wanted.role is not None:
            statement = statement.where(Conversation.role_context == wanted.role)
        if wanted.scope is not None:
            statement = statement.where(Conversation.scope == wanted.scope)
        if wanted.text is not None:
            # Without a name and a reference, the first message is the title.
            untitled = and_(
                Conversation.title.is_(None),
                Conversation.linked_complaint_id.is_(None),
                Conversation.linked_work_order_id.is_(None),
            )
            first_message = case((untitled, self._first_message()))
            searched = (
                Conversation.title,
                Complaint.reference,
                WorkOrder.reference,
                first_message,
            )
            statement = statement.where(
                or_(*(column.icontains(wanted.text, autoescape=True) for column in searched))
            )
        order = (Conversation.last_activity_at, Conversation.id)
        if after_id is not None:
            # Through the same visibility rule: a foreign ID in the cursor finds nothing.
            position = (
                self._visible()
                .where(Conversation.id == after_id)
                .with_only_columns(*order)
                .correlate(None)
                .scalar_subquery()
            )
            statement = statement.where(tuple_(*order) < position)
        return self._read(statement.order_by(*(column.desc() for column in order)).limit(limit))

    def find_active(
        self, role: Role, *, complaint_id: UUID | None, work_order_id: UUID | None
    ) -> UUID | None:
        return self._session.scalar(
            self._visible()
            .with_only_columns(Conversation.id)
            .where(
                Conversation.role_context == role,
                Conversation.status == ConversationStatus.ACTIVE,
                _about(complaint_id=complaint_id, work_order_id=work_order_id),
            )
        )

    def add(self, new: NewConversation) -> UUID | None:
        if self._actor.user_id is None:
            raise RuntimeError("only a person opens a conversation")
        # Waits for another transaction that is adding the same one.
        return self._session.scalar(
            insert(Conversation)
            .values(
                id=uuid4(),
                organization_id=self._actor.organization_id,
                scope=new.scope,
                purpose=new.purpose,
                role_context=new.role,
                customer_account_id=new.customer_account_id,
                created_by_user_id=self._actor.user_id,
                status=ConversationStatus.ACTIVE,
                linked_complaint_id=new.complaint_id,
                linked_work_order_id=new.work_order_id,
                linked_asset_id=new.asset_id,
                version=1,
            )
            .on_conflict_do_nothing()
            .returning(Conversation.id)
        )

    def rename(
        self, conversation_id: UUID, title: str | None, *, expected_version: int
    ) -> ConversationRecord:
        row = self._session.scalars(
            self._visible()
            .where(Conversation.id == conversation_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        ).one_or_none()
        if row is None:
            raise NotFoundError()
        if row.version != expected_version:
            raise StaleVersionError(details={"current_version": row.version})
        row.title = title
        self._session.flush()
        return self.get(conversation_id)

    def lock(self, conversation_id: UUID) -> None:
        # "NO KEY UPDATE" does not block rows elsewhere that point to the conversation.
        self._session.scalars(
            self._rows.query()
            .where(Conversation.id == conversation_id)
            .with_for_update(key_share=True)
            # Not a copy that this session has loaded before it waited.
            .execution_options(populate_existing=True)
        ).all()

    def link(self, conversation_id: UUID, complaint_id: UUID, account_id: UUID) -> None:
        row = self._rows.get(conversation_id)
        if row.linked_complaint_id is not None:
            raise ConflictError("This conversation is about a complaint already.")
        row.linked_complaint_id = complaint_id
        row.customer_account_id = account_id
        self._session.flush()

    def lock_for_card(
        self,
        role: Role,
        *,
        complaint_id: UUID | None = None,
        work_order_id: UUID | None = None,
        user_id: UUID | None = None,
    ) -> Sequence[UUID]:
        if (complaint_id is None) == (work_order_id is None):
            raise ValueError("say which complaint or which job the card is about")
        statement = (
            self._rows.query()
            .with_only_columns(Conversation.id)
            .where(
                Conversation.role_context == role,
                Conversation.status == ConversationStatus.ACTIVE,
                _about(complaint_id=complaint_id, work_order_id=work_order_id),
            )
        )
        if user_id is not None:
            statement = statement.where(Conversation.created_by_user_id == user_id)
        # Always in the same order, so two cards never wait for each other.
        return self._session.scalars(
            statement.order_by(Conversation.id).with_for_update(key_share=True)
        ).all()

    def add_message(self, conversation_id: UUID, new: NewMessage) -> None:
        last = self._session.scalar(
            self._messages.query()
            .with_only_columns(func.max(Message.sequence))
            .where(Message.conversation_id == conversation_id)
        )
        card = new.card
        self._messages.add(
            Message(
                id=new.id,
                conversation_id=conversation_id,
                sequence=(last or 0) + 1,
                message_type=new.type,
                sender_user_id=new.sender_user_id,
                content=new.content,
                run_id=new.run_id,
                outcome=new.outcome,
                structured_content=null()
                if new.sources is None
                else {"sources": [one.as_json() for one in new.sources]},
                card_type=card and card.type,
                information_request_id=card and card.information_request_id,
                status_history_id=card and card.status_history_id,
                approval_request_id=card and card.approval_request_id,
                prepared_action_id=card and card.prepared_action_id,
            )
        )
        # Not through the row: that would raise its version, and a rename would fail.
        self._session.execute(
            update(Conversation)
            .where(
                Conversation.organization_id == self._actor.organization_id,
                Conversation.id == conversation_id,
            )
            .values(last_activity_at=func.clock_timestamp())
            .execution_options(synchronize_session=False)
        )

    def message(self, conversation_id: UUID, message_id: UUID) -> MessageRecord:
        rows = self._session.scalars(
            self._messages.query().where(
                Message.conversation_id == conversation_id, Message.id == message_id
            )
        )
        found = self._with_tools(rows)
        if not found:
            raise NotFoundError()
        return found[0]

    def _with_tools(self, messages: Iterable[Message]) -> Sequence[MessageRecord]:
        rows = list(messages)
        tools: dict[UUID, list[ToolCall]] = {}
        run_ids = [row.run_id for row in rows if row.run_id is not None]
        if run_ids:
            for tool in self._session.scalars(
                select(ToolExecution)
                .where(
                    ToolExecution.organization_id == self._actor.organization_id,
                    ToolExecution.run_id.in_(run_ids),
                )
                .order_by(ToolExecution.created_at)
            ):
                tools.setdefault(tool.run_id, []).append(
                    ToolCall(id=tool.id, name=tool.tool_name, status=tool.status)
                )
        sources = {row.id: _saved_sources(row) for row in rows}
        shown = shown_sources(
            self._session,
            self._actor.organization_id,
            [one for saved in sources.values() for one in saved or ()],
        )
        return [
            MessageRecord(
                id=row.id,
                type=row.message_type,
                content=row.content,
                created_at=row.created_at,
                run_id=row.run_id,
                outcome=row.outcome,
                tool_calls=tools.get(row.run_id, ()) if row.run_id is not None else (),
                card=None
                if row.card_type is None
                else CardLink(
                    type=row.card_type,
                    information_request_id=row.information_request_id,
                    status_history_id=row.status_history_id,
                    approval_request_id=row.approval_request_id,
                    prepared_action_id=row.prepared_action_id,
                ),
                sources=None
                if (saved := sources[row.id]) is None
                else tuple(shown[one] for one in saved),
            )
            for row in rows
        ]

    def _position(self, conversation_id: UUID, message_id: UUID) -> int:
        sequence = self._session.scalar(
            self._messages.query()
            .with_only_columns(Message.sequence)
            .where(Message.conversation_id == conversation_id, Message.id == message_id)
        )
        if sequence is None:
            raise NotFoundError()
        return sequence

    def messages_before(
        self, conversation_id: UUID, before_id: UUID | None, *, limit: int
    ) -> Sequence[MessageRecord]:
        statement = self._messages.query().where(Message.conversation_id == conversation_id)
        if before_id is not None:
            statement = statement.where(
                Message.sequence < self._position(conversation_id, before_id)
            )
        rows = self._session.scalars(statement.order_by(Message.sequence.desc()).limit(limit))
        return self._with_tools(rows)

    def messages_after(
        self, conversation_id: UUID, after_id: UUID, *, limit: int
    ) -> Sequence[MessageRecord]:
        rows = self._session.scalars(
            self._messages.query()
            .where(
                Message.conversation_id == conversation_id,
                Message.sequence > self._position(conversation_id, after_id),
            )
            .order_by(Message.sequence)
            .limit(limit)
        )
        return self._with_tools(rows)


def _saved_sources(row: Message) -> list[Source] | None:
    content = row.structured_content
    return None if content is None else [Source.of(one) for one in content["sources"]]
