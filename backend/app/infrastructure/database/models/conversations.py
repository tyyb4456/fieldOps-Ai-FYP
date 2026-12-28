"""Conversations, messages with their cards, and the runs that answer them (Doc 03 §4.4)."""

from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import CheckConstraint, ForeignKey, Index, UniqueConstraint, func, text
from sqlalchemy.orm import Mapped, mapped_column

from app.domain.conversations.actions import ActionEffect, ActionKind, ActionStatus
from app.domain.conversations.enums import (
    CardType,
    ConversationPurpose,
    ConversationScope,
    ConversationStatus,
    MessageType,
    RunError,
    RunEventType,
    RunOutcome,
    RunStatus,
    ToolStatus,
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
        UniqueConstraint("organization_id", "id"),
        UniqueConstraint("conversation_id", "sequence"),
        # A run has one answer.
        UniqueConstraint("run_id"),
        tenant_fk("messages", "conversation_id", "conversations"),
        # Runs point to the message that they answer, so this key is added after both tables.
        tenant_fk("messages", "run_id", "agent_runs", use_alter=True),
        # A card points to what it shows. These tables point to conversations over complaints.
        tenant_fk("messages", "information_request_id", "information_requests", use_alter=True),
        tenant_fk("messages", "status_history_id", "complaint_status_history", use_alter=True),
        tenant_fk("messages", "approval_request_id", "approval_requests", use_alter=True),
        tenant_fk("messages", "prepared_action_id", "prepared_actions", use_alter=True),
        # Nothing is shown twice in one conversation.
        UniqueConstraint("conversation_id", "information_request_id"),
        UniqueConstraint("conversation_id", "status_history_id"),
        UniqueConstraint("conversation_id", "approval_request_id"),
        UniqueConstraint("conversation_id", "prepared_action_id"),
        # Without it, each card that is deleted reads the whole table (ADR 0016).
        Index(
            "ix_messages_prepared_action_id",
            "prepared_action_id",
            postgresql_where=text("prepared_action_id IS NOT NULL"),
        ),
        CheckConstraint("sequence > 0", name="sequence_positive"),
        CheckConstraint(
            "(message_type = 'user') = (sender_user_id IS NOT NULL)", name="user_message_has_sender"
        ),
        CheckConstraint(
            "run_id IS NULL OR message_type = 'assistant'", name="only_answers_have_a_run"
        ),
        CheckConstraint("(run_id IS NULL) = (outcome IS NULL)", name="answer_has_outcome"),
        CheckConstraint(
            "(message_type = 'card') = (card_type IS NOT NULL)", name="only_cards_have_a_card_type"
        ),
        CheckConstraint(
            "num_nonnulls(information_request_id, status_history_id, approval_request_id,"
            " prepared_action_id) = num_nonnulls(card_type)",
            name="card_shows_one_thing",
        ),
        CheckConstraint(
            "(information_request_id IS NOT NULL)"
            " = (card_type IS NOT DISTINCT FROM 'information_request')",
            name="question_card_shows_a_question",
        ),
        CheckConstraint(
            "(prepared_action_id IS NOT NULL) = (card_type IS NOT DISTINCT FROM 'confirmation')",
            name="confirmation_card_shows_an_action",
        ),
    )

    conversation_id: Mapped[UUID]
    sequence: Mapped[int]
    message_type: Mapped[MessageType] = mapped_column(enum_type(MessageType, "message_type"))
    sender_user_id: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))
    # Can be empty when an answer ended before its first word. Of a card, its title.
    content: Mapped[str]
    structured_content: Mapped[JsonObject | None]
    # Only for answers: which run wrote it, and how that ended.
    run_id: Mapped[UUID | None]
    outcome: Mapped[RunOutcome | None] = mapped_column(enum_type(RunOutcome, "outcome"))
    # Only for cards: exactly one of the links. A status card shows a change of the complaint, or
    # the customer's request to cancel it.
    card_type: Mapped[CardType | None] = mapped_column(enum_type(CardType, "card_type"))
    information_request_id: Mapped[UUID | None]
    status_history_id: Mapped[UUID | None]
    approval_request_id: Mapped[UUID | None]
    prepared_action_id: Mapped[UUID | None]


_ACTIVE = "status IN ('queued', 'running')"


class AgentRun(CreatedAtMixin, TenantBase):
    """One try to answer one message (ADR 0009). Trying again makes another row."""

    __tablename__ = "agent_runs"
    __table_args__ = (
        UniqueConstraint("organization_id", "id"),
        UniqueConstraint("answer_message_id"),
        tenant_fk("agent_runs", "conversation_id", "conversations"),
        tenant_fk("agent_runs", "user_message_id", "messages"),
        CheckConstraint(f"({_ACTIVE}) = (finished_at IS NULL)", name="ended_run_has_time"),
        CheckConstraint(
            "(status IN ('failed', 'interrupted')) = (error_code IS NOT NULL)",
            name="broken_run_has_error",
        ),
        CheckConstraint("event_count >= 0", name="event_count_not_negative"),
        CheckConstraint(
            "model_calls >= 0 AND input_tokens >= 0 AND output_tokens >= 0",
            name="usage_not_negative",
        ),
        # A conversation has at most one answer at a time. Also finds the lost ones.
        Index(
            "uq_agent_runs_active", "conversation_id", unique=True, postgresql_where=text(_ACTIVE)
        ),
        Index(None, "organization_id", "conversation_id", "created_at"),
        Index(None, "organization_id", "created_by_user_id", "created_at"),
        # The limit for one day counts the runs of all organizations.
        Index(None, "created_at"),
        # Without it, each message that is deleted reads the whole table (ADR 0016).
        Index(None, "user_message_id"),
        Index(
            "ix_agent_runs_with_events",
            "finished_at",
            postgresql_where=text("finished_at IS NOT NULL AND events_deleted_at IS NULL"),
        ),
    )

    conversation_id: Mapped[UUID]
    user_message_id: Mapped[UUID]
    # The ID that the answer gets. The message itself is saved at the end, so there is no key.
    answer_message_id: Mapped[UUID]
    created_by_user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    # Who answers: an agent, or the stand-in.
    responder: Mapped[str]
    # Only for an agent: the model that worked last, and which version of its rules it had.
    model: Mapped[str | None]
    prompt_version: Mapped[str | None]
    # Only calls that ended. The provider counts the tokens.
    model_calls: Mapped[int] = mapped_column(default=0)
    input_tokens: Mapped[int] = mapped_column(default=0)
    output_tokens: Mapped[int] = mapped_column(default=0)
    status: Mapped[RunStatus] = mapped_column(
        enum_type(RunStatus, "status"), default=RunStatus.QUEUED
    )
    error_code: Mapped[RunError | None] = mapped_column(enum_type(RunError, "error_code"))
    # The number of the last event. Raising it also locks the row, so numbers have no gaps.
    event_count: Mapped[int] = mapped_column(default=0)
    heartbeat_at: Mapped[datetime] = mapped_column(server_default=func.now())
    started_at: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]
    events_deleted_at: Mapped[datetime | None]
    request_id: Mapped[str | None]


class AgentRunEvent(CreatedAtMixin, TenantBase):
    """What the stream sends, in this order. Deleted a day after the end of the run."""

    __tablename__ = "agent_run_events"
    __table_args__ = (
        UniqueConstraint("run_id", "sequence"),
        tenant_fk("agent_run_events", "run_id", "agent_runs"),
        CheckConstraint("sequence > 0", name="sequence_positive"),
        Index(
            "uq_agent_run_events_last",
            "run_id",
            unique=True,
            postgresql_where=text("event_type IN ('message_completed', 'stream_error')"),
        ),
    )

    run_id: Mapped[UUID]
    sequence: Mapped[int]
    event_type: Mapped[RunEventType] = mapped_column(enum_type(RunEventType, "event_type"))
    payload: Mapped[JsonObject]


class PreparedAction(TimestampMixin, TenantBase):
    """What the assistant has prepared for a customer, for an admin (ADR 0012): a decision, the
    release of a technician, or a change of a complaint, or for a technician (ADR 0013): a blocker,
    photos and files, an answer, or a report. It changes nothing until the person confirms it.

    Whoever changes a row locks its conversation first.
    """

    __tablename__ = "prepared_actions"
    __table_args__ = (
        UniqueConstraint("organization_id", "id"),
        tenant_fk("prepared_actions", "conversation_id", "conversations"),
        tenant_fk("prepared_actions", "run_id", "agent_runs"),
        tenant_fk("prepared_actions", "complaint_id", "complaints"),
        tenant_fk("prepared_actions", "information_request_id", "information_requests"),
        tenant_fk("prepared_actions", "asset_id", "assets"),
        tenant_fk("prepared_actions", "follow_up_of_complaint_id", "complaints"),
        tenant_fk("prepared_actions", "approval_request_id", "approval_requests"),
        tenant_fk("prepared_actions", "technician_profile_id", "technician_profiles"),
        tenant_fk("prepared_actions", "assignment_id", "technician_assignments"),
        tenant_fk("prepared_actions", "work_order_id", "work_orders"),
        CheckConstraint(
            "(kind = 'answer_question') = (information_request_id IS NOT NULL)",
            name="only_answers_have_a_question",
        ),
        CheckConstraint(
            "(kind = 'decide_review') = (approval_request_id IS NOT NULL)",
            name="only_decisions_have_a_review",
        ),
        # The click creates the complaint, so before it there is none.
        CheckConstraint(
            "(complaint_id IS NULL) = (kind = 'create_complaint' AND status <> 'done')",
            name="has_a_complaint",
        ),
        CheckConstraint(
            "(kind = 'create_complaint' AND status = 'done')"
            " = (result IS NOT DISTINCT FROM 'created')",
            name="only_new_problems_are_created",
        ),
        CheckConstraint(
            "kind IN ('create_complaint', 'change_complaint') OR asset_id IS NULL",
            name="only_reports_and_changes_have_equipment",
        ),
        CheckConstraint(
            "kind = 'create_complaint' OR follow_up_of_complaint_id IS NULL",
            name="only_new_problems_follow_up",
        ),
        CheckConstraint(
            "kind = 'decide_review' OR technician_profile_id IS NULL",
            name="only_decisions_choose_a_technician",
        ),
        CheckConstraint(
            "(kind = 'release_assignment') = (assignment_id IS NOT NULL)",
            name="only_releases_have_an_assignment",
        ),
        CheckConstraint(
            "kind NOT IN ('report_blocker', 'add_files', 'submit_completion')"
            " OR work_order_id IS NOT NULL",
            name="work_has_a_job",
        ),
        # The answer of a technician has one too, and the answer of a customer has none.
        CheckConstraint(
            "kind IN ('report_blocker', 'add_files', 'submit_completion', 'answer_question')"
            " OR work_order_id IS NULL",
            name="only_work_has_a_job",
        ),
        CheckConstraint("(status = 'open') = (closed_at IS NULL)", name="closed_has_time"),
        CheckConstraint("(status = 'done') = (result IS NOT NULL)", name="done_has_result"),
        CheckConstraint("(status = 'failed') = (error_code IS NOT NULL)", name="failed_has_error"),
        CheckConstraint(
            "status = 'failed' OR error_details IS NULL", name="only_failed_has_details"
        ),
        # A chat never has two that wait for the person.
        Index(
            "uq_prepared_actions_open",
            "conversation_id",
            unique=True,
            postgresql_where=text("status = 'open'"),
        ),
        Index(None, "organization_id", "conversation_id", "created_at"),
        # For deleting the answers (ADR 0016).
        Index(None, "run_id"),
    )

    conversation_id: Mapped[UUID]
    # The answer that has prepared it.
    run_id: Mapped[UUID]
    kind: Mapped[ActionKind] = mapped_column(enum_type(ActionKind, "kind"))
    # Of a new problem: filled in by the click that creates it.
    complaint_id: Mapped[UUID | None]
    information_request_id: Mapped[UUID | None]
    # Of a new problem: the equipment. Of a change: the new equipment.
    asset_id: Mapped[UUID | None]
    # Only of a new problem: the finished complaint that it goes on with.
    follow_up_of_complaint_id: Mapped[UUID | None]
    # Only of an admin's decision: the review that it decides.
    approval_request_id: Mapped[UUID | None]
    # Only when that decision assigns somebody: the technician that the admin has chosen.
    technician_profile_id: Mapped[UUID | None]
    # Only of a release: who has the job. A later technician of the same job is another one.
    assignment_id: Mapped[UUID | None]
    # Only of a technician's card: the job that it is about.
    work_order_id: Mapped[UUID | None]
    # Exactly what will be saved: the ``reason``, the ``answers``, the new problem, the
    # ``decision`` with its ``comment``, the ``changes``, or for a technician the blocker or the
    # ``report``, with the ``basis`` from which it was made.
    content: Mapped[JsonObject]
    status: Mapped[ActionStatus] = mapped_column(
        enum_type(ActionStatus, "status"), default=ActionStatus.OPEN
    )
    result: Mapped[ActionEffect | None] = mapped_column(enum_type(ActionEffect, "result"))
    # The stable code of the error, never its text.
    error_code: Mapped[str | None]
    # Why a technician could not take the job: the codes that the review screen gets.
    error_details: Mapped[JsonObject | None]
    expires_at: Mapped[datetime]
    closed_at: Mapped[datetime | None]


class ToolExecution(CreatedAtMixin, TenantBase):
    """What an answer looked up or did. No secrets, and no copy of what was found or written."""

    __tablename__ = "tool_executions"
    __table_args__ = (
        tenant_fk("tool_executions", "run_id", "agent_runs"),
        CheckConstraint("(status = 'running') = (finished_at IS NULL)", name="ended_tool_has_time"),
        Index(None, "organization_id", "run_id"),
    )

    run_id: Mapped[UUID]
    tool_name: Mapped[str]
    arguments: Mapped[JsonObject]
    status: Mapped[ToolStatus] = mapped_column(
        enum_type(ToolStatus, "status"), default=ToolStatus.RUNNING
    )
    # The stable code of an error, never its text.
    error_code: Mapped[str | None]
    finished_at: Mapped[datetime | None]
