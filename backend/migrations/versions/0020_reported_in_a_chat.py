"""A new problem that the assistant has prepared, and that the customer reports with the card.

Revision ID: 0020
Revises: 0019
"""

import sqlalchemy as sa
from alembic import op

revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None

_TABLE = "prepared_actions"
_OLD_KINDS = ("cancel_complaint", "reopen_complaint", "answer_question")
_OLD_RESULTS = ("cancelled", "cancellation_requested", "reopened", "answered", "completed")
# The click creates the complaint, so before it there is none.
_RULES = {
    "has_a_complaint": "(complaint_id IS NULL) = (kind = 'create_complaint' AND status <> 'done')",
    "only_new_problems_are_created": "(kind = 'create_complaint' AND status = 'done')"
    " = (result IS NOT DISTINCT FROM 'created')",
    "only_new_problems_have_equipment": "kind = 'create_complaint'"
    " OR num_nonnulls(asset_id, follow_up_of_complaint_id) = 0",
}
_LINKS = {"asset_id": "assets", "follow_up_of_complaint_id": "complaints"}


def _allow(column: str, values: tuple[str, ...]) -> None:
    name = op.f(f"ck_{_TABLE}_{column}")
    op.drop_constraint(name, _TABLE, type_="check")
    op.create_check_constraint(
        name, _TABLE, f"{column} IN ({', '.join(f"'{value}'" for value in values)})"
    )


def upgrade() -> None:
    op.alter_column(_TABLE, "complaint_id", existing_type=sa.Uuid(), nullable=True)
    for column, target in _LINKS.items():
        op.add_column(_TABLE, sa.Column(column, sa.Uuid(), nullable=True))
        op.create_foreign_key(
            f"fk_{_TABLE}_{column}",
            _TABLE,
            target,
            ["organization_id", column],
            ["organization_id", "id"],
        )
    _allow("kind", (*_OLD_KINDS, "create_complaint"))
    _allow("result", (*_OLD_RESULTS, "created"))
    for name, condition in _RULES.items():
        op.create_check_constraint(op.f(f"ck_{_TABLE}_{name}"), _TABLE, condition)


def downgrade() -> None:
    """The cards of new problems are deleted with what they show. The complaints that came from
    them stay, and so do their links to the chats."""
    op.execute(
        "DELETE FROM messages USING prepared_actions"
        " WHERE messages.organization_id = prepared_actions.organization_id"
        " AND messages.prepared_action_id = prepared_actions.id"
        " AND prepared_actions.kind = 'create_complaint'"
    )
    op.execute("DELETE FROM prepared_actions WHERE kind = 'create_complaint'")
    for name in _RULES:
        op.drop_constraint(op.f(f"ck_{_TABLE}_{name}"), _TABLE, type_="check")
    _allow("result", _OLD_RESULTS)
    _allow("kind", _OLD_KINDS)
    for column in _LINKS:
        op.drop_constraint(f"fk_{_TABLE}_{column}", _TABLE, type_="foreignkey")
        op.drop_column(_TABLE, column)
    op.alter_column(_TABLE, "complaint_id", existing_type=sa.Uuid(), nullable=False)
