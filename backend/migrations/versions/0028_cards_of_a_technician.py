"""A blocker, photos and files, an answer, and a report on the cards of a technician's chat
(ADR 0013, Part C).

Revision ID: 0028
Revises: 0027
"""

import sqlalchemy as sa
from alembic import op

revision = "0028"
down_revision = "0027"
branch_labels = None
depends_on = None

_TABLE = "prepared_actions"
_COLUMN = "work_order_id"
_OLD_KINDS = (
    "cancel_complaint",
    "reopen_complaint",
    "answer_question",
    "create_complaint",
    "decide_review",
    "release_assignment",
    "change_complaint",
)
_NEW_KINDS = ("report_blocker", "add_files", "submit_completion")
_OLD_RESULTS = (
    "cancelled",
    "cancellation_requested",
    "reopened",
    "answered",
    "completed",
    "created",
    "approved",
    "rejected",
    "changes_requested",
    "released",
    "changed",
)
_NEW_RESULTS = ("blocker_reported", "files_added", "report_sent")
_RULES = {
    "work_has_a_job": (
        f"kind NOT IN ('report_blocker', 'add_files', 'submit_completion') OR {_COLUMN} IS NOT NULL"
    ),
    "only_work_has_a_job": (
        "kind IN ('report_blocker', 'add_files', 'submit_completion', 'answer_question')"
        f" OR {_COLUMN} IS NULL"
    ),
}


def _name(rule: str) -> str:
    return op.f(f"ck_{_TABLE}_{rule}")


def _allow(column: str, values: tuple[str, ...]) -> None:
    op.drop_constraint(_name(column), _TABLE, type_="check")
    op.create_check_constraint(
        _name(column), _TABLE, f"{column} IN ({', '.join(f"'{value}'" for value in values)})"
    )


def upgrade() -> None:
    op.add_column(_TABLE, sa.Column(_COLUMN, sa.Uuid(), nullable=True))
    op.create_foreign_key(
        f"fk_{_TABLE}_{_COLUMN}",
        _TABLE,
        "work_orders",
        ["organization_id", _COLUMN],
        ["organization_id", "id"],
    )
    _allow("kind", (*_OLD_KINDS, *_NEW_KINDS))
    _allow("result", (*_OLD_RESULTS, *_NEW_RESULTS))
    for rule, condition in _RULES.items():
        op.create_check_constraint(_name(rule), _TABLE, condition)


def downgrade() -> None:
    """Every card with a job is a technician's, and is deleted with what shows it. What a click
    on them has done stays, as if it was done on the page of the job."""
    op.execute(
        "DELETE FROM messages USING prepared_actions"
        " WHERE messages.organization_id = prepared_actions.organization_id"
        " AND messages.prepared_action_id = prepared_actions.id"
        " AND prepared_actions.work_order_id IS NOT NULL"
    )
    op.execute("DELETE FROM prepared_actions WHERE work_order_id IS NOT NULL")
    for rule in _RULES:
        op.drop_constraint(_name(rule), _TABLE, type_="check")
    _allow("result", _OLD_RESULTS)
    _allow("kind", _OLD_KINDS)
    op.drop_constraint(f"fk_{_TABLE}_{_COLUMN}", _TABLE, type_="foreignkey")
    op.drop_column(_TABLE, _COLUMN)
