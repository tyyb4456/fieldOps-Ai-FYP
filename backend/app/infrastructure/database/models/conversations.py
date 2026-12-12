"""Conversations and messages (Doc 03 §4.4). Cards arrive in Phase 5."""

from uuid import UUID

from sqlalchemy import CheckConstraint, ForeignKey, Index, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from app.domain.conversations.enums import (
    ConversationPurpose,
    ConversationScope,
    ConversationStatus,
    MessageType,
)
from app.domain.organizations.enums import Role
from app.infrastructure.database.base import (
    Base,
    CreatedAtMixin,
    IdMixin,
    JsonObject,
    TenantMixin,
    TimestampMixin,
    enum_type,
    tenant_fk,
)


class Conversation(IdMixin, TenantMixin, TimestampMixin, Base):
    __tablename__ = "conversations"
    __table_args__ = (
        UniqueConstraint("organization_id", "id"),
        tenant_fk("conversations", "customer_account_id", "customer_accounts"),
        tenant_fk("conversations", "linked_asset_id", "assets"),
        # Complaints and work orders point back here, so these keys are added after both tables.
        tenant_fk("conversations", "linked_complaint_id", "complaints", use_alter=True),
        tenant_fk("conversations", "linked_work_order_id", "work_orders", use_alter=True),
        CheckConstraint(
            "scope <> 'work_order' OR linked_work_order_id IS NOT NULL",
            name="work_order_scope_has_link",
        ),
        # One active conversation per person and linked item, so reopening a chat resumes it.
        Index(
            "uq_conversations_active_complaint",
            "organization_id",
            "created_by_user_id",
            "linked_complaint_id",
            unique=True,
            postgresql_where=text(
                "scope = 'complaint' AND status = 'active' AND linked_complaint_id IS NOT NULL"
            ),
        ),
        Index(
            "uq_conversations_active_work_order",
            "organization_id",
            "created_by_user_id",
            "linked_work_order_id",
            unique=True,
            postgresql_where=text("scope = 'work_order' AND status = 'active'"),
        ),
        Index(None, "organization_id", "created_by_user_id", "updated_at"),
        Index(None, "organization_id", "linked_complaint_id"),
    )

    scope: Mapped[ConversationScope] = mapped_column(enum_type(ConversationScope, "scope"))
    purpose: Mapped[ConversationPurpose | None] = mapped_column(
        enum_type(ConversationPurpose, "purpose")
    )
    # Chosen by the server from the actor's role, never by the client or the model.
    role_context: Mapped[Role] = mapped_column(enum_type(Role, "role_context"))
    customer_account_id: Mapped[UUID | None]
    created_by_user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    channel: Mapped[str] = mapped_column(default="web")
    status: Mapped[ConversationStatus] = mapped_column(
        enum_type(ConversationStatus, "status"), default=ConversationStatus.ACTIVE
    )
    title: Mapped[str | None]
    linked_complaint_id: Mapped[UUID | None]
    linked_work_order_id: Mapped[UUID | None]
    linked_asset_id: Mapped[UUID | None]


class Message(IdMixin, TenantMixin, CreatedAtMixin, Base):
    __tablename__ = "messages"
    __table_args__ = (
        UniqueConstraint("conversation_id", "sequence"),
        tenant_fk("messages", "conversation_id", "conversations"),
        CheckConstraint("sequence > 0", name="sequence_positive"),
        CheckConstraint(
            "(message_type = 'user') = (sender_user_id IS NOT NULL)", name="user_message_has_sender"
        ),
    )

    conversation_id: Mapped[UUID]
    sequence: Mapped[int]
    message_type: Mapped[MessageType] = mapped_column(enum_type(MessageType, "message_type"))
    sender_user_id: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))
    content: Mapped[str]
    structured_content: Mapped[JsonObject | None]
