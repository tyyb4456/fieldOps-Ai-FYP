"""What the assistant has prepared and the customer confirms with a button on a card.

Revision ID: 0019
Revises: 0018
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None

_OLD_LINKS = "information_request_id, status_history_id, approval_request_id"
_NEW_LINKS = f"{_OLD_LINKS}, prepared_action_id"
_CONFIRMATION = "(prepared_action_id IS NOT NULL) = (card_type IS NOT DISTINCT FROM 'confirmation')"


def _allow_cards(links: str, *types: str) -> None:
    values = ", ".join(f"'{one}'" for one in types)
    for name, condition in {
        "card_type": f"card_type IN ({values})",
        "card_shows_one_thing": f"num_nonnulls({links}) = num_nonnulls(card_type)",
    }.items():
        op.drop_constraint(op.f(f"ck_messages_{name}"), "messages", type_="check")
        op.create_check_constraint(op.f(f"ck_messages_{name}"), "messages", condition)


def upgrade() -> None:
    op.create_table(
        "prepared_actions",
        sa.Column("conversation_id", sa.Uuid(), nullable=False),
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=50), nullable=False),
        sa.Column("complaint_id", sa.Uuid(), nullable=False),
        sa.Column("information_request_id", sa.Uuid(), nullable=True),
        sa.Column("content", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("status", sa.String(length=50), nullable=False),
        sa.Column("result", sa.String(length=50), nullable=True),
        sa.Column("error_code", sa.Text(), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            "kind IN ('cancel_complaint', 'reopen_complaint', 'answer_question')",
            name=op.f("ck_prepared_actions_kind"),
        ),
        sa.CheckConstraint(
            "status IN ('open', 'done', 'refused', 'replaced', 'failed')",
            name=op.f("ck_prepared_actions_status"),
        ),
        sa.CheckConstraint(
            "result IN ('cancelled', 'cancellation_requested', 'reopened', 'answered',"
            " 'completed')",
            name=op.f("ck_prepared_actions_result"),
        ),
        sa.CheckConstraint(
            "(kind = 'answer_question') = (information_request_id IS NOT NULL)",
            name=op.f("ck_prepared_actions_only_answers_have_a_question"),
        ),
        sa.CheckConstraint(
            "(status = 'open') = (closed_at IS NULL)",
            name=op.f("ck_prepared_actions_closed_has_time"),
        ),
        sa.CheckConstraint(
            "(status = 'done') = (result IS NOT NULL)",
            name=op.f("ck_prepared_actions_done_has_result"),
        ),
        sa.CheckConstraint(
            "(status = 'failed') = (error_code IS NOT NULL)",
            name=op.f("ck_prepared_actions_failed_has_error"),
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_prepared_actions_organization_id"),
        ),
        *(
            sa.ForeignKeyConstraint(
                ["organization_id", column],
                [f"{target}.organization_id", f"{target}.id"],
                name=f"fk_prepared_actions_{column}",
            )
            for column, target in (
                ("conversation_id", "conversations"),
                ("run_id", "agent_runs"),
                ("complaint_id", "complaints"),
                ("information_request_id", "information_requests"),
            )
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_prepared_actions")),
        sa.UniqueConstraint(
            "organization_id", "id", name=op.f("uq_prepared_actions_organization_id_id")
        ),
    )
    op.create_index(
        "uq_prepared_actions_open",
        "prepared_actions",
        ["conversation_id"],
        unique=True,
        postgresql_where=sa.text("status = 'open'"),
    )
    op.create_index(
        op.f("ix_prepared_actions_organization_id_conversation_id_created_at"),
        "prepared_actions",
        ["organization_id", "conversation_id", "created_at"],
    )

    op.add_column("messages", sa.Column("prepared_action_id", sa.Uuid(), nullable=True))
    _allow_cards(_NEW_LINKS, "information_request", "status_update", "confirmation")
    op.create_check_constraint(
        op.f("ck_messages_confirmation_card_shows_an_action"), "messages", _CONFIRMATION
    )
    op.create_unique_constraint(
        op.f("uq_messages_conversation_id_prepared_action_id"),
        "messages",
        ["conversation_id", "prepared_action_id"],
    )
    op.create_foreign_key(
        "fk_messages_prepared_action_id",
        "messages",
        "prepared_actions",
        ["organization_id", "prepared_action_id"],
        ["organization_id", "id"],
    )


def downgrade() -> None:
    """The cards are deleted with what they show. What a customer has confirmed stays: it is
    saved in the complaint itself."""
    op.execute("DELETE FROM messages WHERE card_type = 'confirmation'")
    op.drop_constraint("fk_messages_prepared_action_id", "messages", type_="foreignkey")
    op.drop_constraint(
        op.f("uq_messages_conversation_id_prepared_action_id"), "messages", type_="unique"
    )
    op.drop_constraint(
        op.f("ck_messages_confirmation_card_shows_an_action"), "messages", type_="check"
    )
    _allow_cards(_OLD_LINKS, "information_request", "status_update")
    op.drop_column("messages", "prepared_action_id")
    op.drop_table("prepared_actions")
