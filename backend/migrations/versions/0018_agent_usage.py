"""Which model answered, and how much it read and wrote.

Revision ID: 0018
Revises: 0017
"""

import sqlalchemy as sa
from alembic import op

revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None

_COUNTS = ("model_calls", "input_tokens", "output_tokens")
_ERRORS = ("ANSWER_FAILED", "ANSWER_TOO_LONG", "ANSWER_INTERRUPTED")


def _allow_errors(*codes: str) -> None:
    op.drop_constraint(op.f("ck_agent_runs_error_code"), "agent_runs", type_="check")
    values = ", ".join(f"'{code}'" for code in codes)
    op.create_check_constraint(
        op.f("ck_agent_runs_error_code"), "agent_runs", f"error_code IN ({values})"
    )


def upgrade() -> None:
    op.add_column("agent_runs", sa.Column("model", sa.Text(), nullable=True))
    op.add_column("agent_runs", sa.Column("prompt_version", sa.Text(), nullable=True))
    for column in _COUNTS:
        # The default is only for the rows that exist already.
        op.add_column(
            "agent_runs", sa.Column(column, sa.Integer(), nullable=False, server_default="0")
        )
        op.alter_column("agent_runs", column, server_default=None)
    op.create_check_constraint(
        op.f("ck_agent_runs_usage_not_negative"),
        "agent_runs",
        "model_calls >= 0 AND input_tokens >= 0 AND output_tokens >= 0",
    )
    op.create_index(op.f("ix_agent_runs_created_at"), "agent_runs", ["created_at"])
    _allow_errors(*_ERRORS, "ASSISTANT_UNAVAILABLE")


def downgrade() -> None:
    """The new error becomes the general one, because the old check does not know it."""
    op.execute(
        "UPDATE agent_runs SET error_code = 'ANSWER_FAILED'"
        " WHERE error_code = 'ASSISTANT_UNAVAILABLE'"
    )
    _allow_errors(*_ERRORS)
    op.drop_index(op.f("ix_agent_runs_created_at"), "agent_runs")
    op.drop_constraint(op.f("ck_agent_runs_usage_not_negative"), "agent_runs", type_="check")
    for column in (*_COUNTS, "prompt_version", "model"):
        op.drop_column("agent_runs", column)
