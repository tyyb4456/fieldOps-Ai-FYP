"""Cards in conversations: questions to a person, and changes of the status.

Revision ID: 0017
Revises: 0016
"""

import sqlalchemy as sa
from alembic import op

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None

# What a card can show, and the table of it.
_LINKS = {
    "information_request_id": "information_requests",
    "status_history_id": "complaint_status_history",
    "approval_request_id": "approval_requests",
}
_CHECKS = {
    "card_type": "card_type IN ('information_request', 'status_update')",
    "only_cards_have_a_card_type": "(message_type = 'card') = (card_type IS NOT NULL)",
    "card_shows_one_thing": "num_nonnulls(information_request_id, status_history_id,"
    " approval_request_id) = num_nonnulls(card_type)",
    "question_card_shows_a_question": "(information_request_id IS NOT NULL)"
    " = (card_type IS NOT DISTINCT FROM 'information_request')",
}


def _allow_types(*types: str) -> None:
    op.drop_constraint(op.f("ck_messages_message_type"), "messages", type_="check")
    values = ", ".join(f"'{one}'" for one in types)
    op.create_check_constraint(
        op.f("ck_messages_message_type"), "messages", f"message_type IN ({values})"
    )


def upgrade() -> None:
    # A link between two tables always includes the organization, so this pair must be unique.
    op.create_unique_constraint(
        op.f("uq_complaint_status_history_organization_id_id"),
        "complaint_status_history",
        ["organization_id", "id"],
    )
    _allow_types("user", "assistant", "card")
    op.add_column("messages", sa.Column("card_type", sa.String(length=50), nullable=True))
    for column in _LINKS:
        op.add_column("messages", sa.Column(column, sa.Uuid(), nullable=True))
    for name, condition in _CHECKS.items():
        op.create_check_constraint(op.f(f"ck_messages_{name}"), "messages", condition)
    for column, target in _LINKS.items():
        op.create_unique_constraint(
            op.f(f"uq_messages_conversation_id_{column}"), "messages", ["conversation_id", column]
        )
        op.create_foreign_key(
            f"fk_messages_{column}",
            "messages",
            target,
            ["organization_id", column],
            ["organization_id", "id"],
        )


def downgrade() -> None:
    """The cards are deleted, because there is no other kind of message that they could be. What
    they show stays in its own tables."""
    op.execute("DELETE FROM messages WHERE message_type = 'card'")
    for column in _LINKS:
        op.drop_constraint(f"fk_messages_{column}", "messages", type_="foreignkey")
        op.drop_constraint(
            op.f(f"uq_messages_conversation_id_{column}"), "messages", type_="unique"
        )
    for name in _CHECKS:
        op.drop_constraint(op.f(f"ck_messages_{name}"), "messages", type_="check")
    for column in ("card_type", *_LINKS):
        op.drop_column("messages", column)
    _allow_types("user", "assistant")
    op.drop_constraint(
        op.f("uq_complaint_status_history_organization_id_id"),
        "complaint_status_history",
        type_="unique",
    )
