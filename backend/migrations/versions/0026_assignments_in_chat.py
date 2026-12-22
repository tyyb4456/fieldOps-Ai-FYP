"""Assignments, releases and changes of a complaint on the cards of an admin's chat (ADR 0012).

Revision ID: 0026
Revises: 0025
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0026"
down_revision = "0025"
branch_labels = None
depends_on = None

_TABLE = "prepared_actions"
_LINKS = {
    "technician_profile_id": "technician_profiles",
    "assignment_id": "technician_assignments",
}
_OLD_KINDS = (
    "cancel_complaint",
    "reopen_complaint",
    "answer_question",
    "create_complaint",
    "decide_review",
)
_NEW_KINDS = ("release_assignment", "change_complaint")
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
)
_NEW_RESULTS = ("released", "changed")
_OLD_EQUIPMENT = (
    "only_new_problems_have_equipment",
    "kind = 'create_complaint' OR num_nonnulls(asset_id, follow_up_of_complaint_id) = 0",
)
_RULES = {
    "only_reports_and_changes_have_equipment": (
        "kind IN ('create_complaint', 'change_complaint') OR asset_id IS NULL"
    ),
    "only_new_problems_follow_up": (
        "kind = 'create_complaint' OR follow_up_of_complaint_id IS NULL"
    ),
    "only_decisions_choose_a_technician": (
        "kind = 'decide_review' OR technician_profile_id IS NULL"
    ),
    "only_releases_have_an_assignment": (
        "(kind = 'release_assignment') = (assignment_id IS NOT NULL)"
    ),
    "only_failed_has_details": "status = 'failed' OR error_details IS NULL",
}


def _name(rule: str) -> str:
    return op.f(f"ck_{_TABLE}_{rule}")


def _allow(column: str, values: tuple[str, ...]) -> None:
    op.drop_constraint(_name(column), _TABLE, type_="check")
    op.create_check_constraint(
        _name(column), _TABLE, f"{column} IN ({', '.join(f"'{value}'" for value in values)})"
    )


def upgrade() -> None:
    for column, target in _LINKS.items():
        op.add_column(_TABLE, sa.Column(column, sa.Uuid(), nullable=True))
        op.create_foreign_key(
            f"fk_{_TABLE}_{column}",
            _TABLE,
            target,
            ["organization_id", column],
            ["organization_id", "id"],
        )
    op.add_column(_TABLE, sa.Column("error_details", postgresql.JSONB(), nullable=True))
    _allow("kind", (*_OLD_KINDS, *_NEW_KINDS))
    _allow("result", (*_OLD_RESULTS, *_NEW_RESULTS))
    op.drop_constraint(_name(_OLD_EQUIPMENT[0]), _TABLE, type_="check")
    for rule, condition in _RULES.items():
        op.create_check_constraint(_name(rule), _TABLE, condition)


def downgrade() -> None:
    """The cards of assignments, releases and changes are deleted with what they show. What a
    click on them has done stays, as if it was done on the screens."""
    op.execute(
        "DELETE FROM messages USING prepared_actions"
        " WHERE messages.organization_id = prepared_actions.organization_id"
        " AND messages.prepared_action_id = prepared_actions.id"
        " AND (prepared_actions.kind IN ('release_assignment', 'change_complaint')"
        " OR prepared_actions.content ->> 'review' = 'assignment_review')"
    )
    op.execute(
        "DELETE FROM prepared_actions"
        " WHERE kind IN ('release_assignment', 'change_complaint')"
        " OR content ->> 'review' = 'assignment_review'"
    )
    for rule in _RULES:
        op.drop_constraint(_name(rule), _TABLE, type_="check")
    op.create_check_constraint(_name(_OLD_EQUIPMENT[0]), _TABLE, _OLD_EQUIPMENT[1])
    _allow("result", _OLD_RESULTS)
    _allow("kind", _OLD_KINDS)
    op.drop_column(_TABLE, "error_details")
    for column in _LINKS:
        op.drop_constraint(f"fk_{_TABLE}_{column}", _TABLE, type_="foreignkey")
        op.drop_column(_TABLE, column)
