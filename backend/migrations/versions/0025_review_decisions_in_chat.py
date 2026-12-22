"""An admin's decision about a review, prepared by the assistant and confirmed on a card (ADR 0012).

Revision ID: 0025
Revises: 0024
"""

import sqlalchemy as sa
from alembic import op

revision = "0025"
down_revision = "0024"
branch_labels = None
depends_on = None

_TABLE = "prepared_actions"
_COLUMN = "approval_request_id"
_OLD_KINDS = ("cancel_complaint", "reopen_complaint", "answer_question", "create_complaint")
_OLD_RESULTS = (
    "cancelled",
    "cancellation_requested",
    "reopened",
    "answered",
    "completed",
    "created",
)
_RULE = "only_decisions_have_a_review"


def _allow(column: str, values: tuple[str, ...]) -> None:
    name = op.f(f"ck_{_TABLE}_{column}")
    op.drop_constraint(name, _TABLE, type_="check")
    op.create_check_constraint(
        name, _TABLE, f"{column} IN ({', '.join(f"'{value}'" for value in values)})"
    )


def upgrade() -> None:
    op.add_column(_TABLE, sa.Column(_COLUMN, sa.Uuid(), nullable=True))
    op.create_foreign_key(
        f"fk_{_TABLE}_{_COLUMN}",
        _TABLE,
        "approval_requests",
        ["organization_id", _COLUMN],
        ["organization_id", "id"],
    )
    _allow("kind", (*_OLD_KINDS, "decide_review"))
    _allow("result", (*_OLD_RESULTS, "approved", "rejected", "changes_requested"))
    op.create_check_constraint(
        op.f(f"ck_{_TABLE}_{_RULE}"),
        _TABLE,
        f"(kind = 'decide_review') = ({_COLUMN} IS NOT NULL)",
    )


def downgrade() -> None:
    """The cards of decisions are deleted with what they show. The decisions that came from them
    stay, as if they were made on the review screen."""
    op.execute(
        "DELETE FROM messages USING prepared_actions"
        " WHERE messages.organization_id = prepared_actions.organization_id"
        " AND messages.prepared_action_id = prepared_actions.id"
        " AND prepared_actions.kind = 'decide_review'"
    )
    op.execute("DELETE FROM prepared_actions WHERE kind = 'decide_review'")
    op.drop_constraint(op.f(f"ck_{_TABLE}_{_RULE}"), _TABLE, type_="check")
    _allow("result", _OLD_RESULTS)
    _allow("kind", _OLD_KINDS)
    op.drop_constraint(f"fk_{_TABLE}_{_COLUMN}", _TABLE, type_="foreignkey")
    op.drop_column(_TABLE, _COLUMN)
