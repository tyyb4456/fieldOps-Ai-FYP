"""Conversations and messages, limited to the person who opened them (Doc 04 §7).

A colleague of the same customer account does not see them, and neither does an admin. The role
of the conversation must be one that the person still has.
"""

from collections.abc import Sequence
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import ColumnElement, Select, and_, false, func, or_, select, tuple_
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.application.context import ActorContext
from app.application.conversations.ports import (
    ConversationFilter,
    ConversationRecord,
    MessageRecord,
    NewConversation,
)
from app.common.exceptions import NotFoundError, StaleVersionError
from app.domain.conversations.enums import ConversationScope, ConversationStatus
from app.domain.conversations.rules import PREVIEW_LENGTH
from app.domain.organizations.enums import Role
from app.infrastructure.database.models import Complaint, Conversation, Message, WorkOrder
from app.infrastructure.repositories.base import TenantRepository
from app.infrastructure.repositories.operations import assigned_to


def _message(row: Message) -> MessageRecord:
    return MessageRecord(
        id=row.id, type=row.message_type, content=row.content, created_at=row.created_at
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

    def _records(self) -> Select[Any]:
        """With the references and the last message that a list shows."""
        organization_id = self._actor.organization_id
        own_jobs = select(WorkOrder.id).where(
            WorkOrder.organization_id == organization_id, assigned_to(self._actor)
        )
        last_message = (
            # More than is shown, because line breaks and spaces are taken out later.
            select(func.substr(Message.content, 1, PREVIEW_LENGTH * 2))
            .where(
                Message.organization_id == organization_id,
                Message.conversation_id == Conversation.id,
            )
            .order_by(Message.sequence.desc())
            .limit(1)
            .correlate(Conversation)
            .scalar_subquery()
        )
        writable = or_(
            Conversation.linked_work_order_id.is_(None),
            Conversation.linked_work_order_id.in_(own_jobs),
        )
        return (
            self._visible()
            .with_only_columns(
                Conversation, Complaint.reference, WorkOrder.reference, last_message, writable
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
                last_message=last_message,
                writable=writable,
            )
            for row, complaint_reference, work_order_reference, last_message, writable in (
                self._session.execute(statement)
            )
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
            searched = (Conversation.title, Complaint.reference, WorkOrder.reference)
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
        # The same conditions as the partial unique indexes.
        if work_order_id is not None:
            about = and_(
                Conversation.scope == ConversationScope.WORK_ORDER,
                Conversation.linked_work_order_id == work_order_id,
            )
        else:
            about = and_(
                Conversation.scope == ConversationScope.COMPLAINT,
                Conversation.linked_complaint_id == complaint_id,
            )
        return self._session.scalar(
            self._visible()
            .with_only_columns(Conversation.id)
            .where(
                Conversation.role_context == role,
                Conversation.status == ConversationStatus.ACTIVE,
                about,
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
        return [_message(row) for row in rows]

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
        return [_message(row) for row in rows]
