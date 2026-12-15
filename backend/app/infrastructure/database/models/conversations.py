"""Conversations and messages (Doc 03 §4.4). Runs and cards follow."""

from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import CheckConstraint, ForeignKey, Index, UniqueConstraint, func, text
from sqlalchemy.orm import Mapped, mapped_column

from app.domain.conversations.enums import (
    ConversationPurpose,
    ConversationScope,
    ConversationStatus,
    MessageType,
)
from app.domain.organizations.enums import Role
from app.infrastructure.database.base import (
    CreatedAtMixin,
    JsonObject,
    TenantBase,
    TimestampMixin,
    VersionMixin,
    enum_type,
    tenant_fk,
)


class Conversation(VersionMixin, TimestampMixin, TenantBase):
    __tablename__ = "conversations"
    __table_args__ = (
        UniqueConstraint("organization_id", "id"),
        UniqueConstraint("agent_thread_id"),
        tenant_fk("conversations", "customer_account_id", "customer_accounts"),
        tenant_fk("conversations", "linked_asset_id", "assets"),
        # Complaints and work orders point back here, so these keys are added after both tables.
        tenant_fk("conversations", "linked_complaint_id", "complaints", use_alter=True),
        tenant_fk("conversations", "linked_work_order_id", "work_orders", use_alter=True),
        CheckConstraint(
            "scope <> 'work_order' OR linked_work_order_id IS NOT NULL",
            name="work_order_scope_has_link",
        ),
        # One active conversation per person, role, and linked item, so reopening a chat
        # resumes it. A person can be an admin and a customer.
        Index(
            "uq_conversations_active_complaint",
            "organization_id",
            "created_by_user_id",
            "role_context",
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
            "role_context",
            "linked_work_order_id",
            unique=True,
            postgresql_where=text("scope = 'work_order' AND status = 'active'"),
        ),
        Index(
            "ix_conversations_by_activity",
            "organization_id",
            "created_by_user_id",
            "last_activity_at",
        ),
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
    # The last message, or the start. ``updated_at`` also changes with a new name.
    last_activity_at: Mapped[datetime] = mapped_column(server_default=func.now())
    # The key of the agent's own memory (Phase 6). Never the ID of this row, never shown.
    agent_thread_id: Mapped[UUID] = mapped_column(
        default=uuid4, server_default=func.gen_random_uuid()
    )


class Message(CreatedAtMixin, TenantBase):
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
