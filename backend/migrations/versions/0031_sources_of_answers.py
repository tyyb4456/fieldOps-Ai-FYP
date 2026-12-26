"""The event that names the sources of an answer (ADR 0014, Part E). The sources of a saved
message are in ``messages.structured_content``, which nothing has used so far.

Revision ID: 0031
Revises: 0030
"""

from alembic import op

revision = "0031"
down_revision = "0030"
branch_labels = None
depends_on = None

_TABLE = "agent_run_events"
_NAME = "ck_agent_run_events_event_type"
_OLD = (
    "message_started",
    "text_delta",
    "tool_call_started",
    "tool_result",
    "confirmation_required",
    "operation_confirmed",
    "operation_failed",
    "approval_pending",
    "workflow_status",
    "agent_status",
    "message_completed",
    "card_posted",
    "stream_error",
)


def _allow(values: tuple[str, ...]) -> None:
    op.drop_constraint(op.f(_NAME), _TABLE, type_="check")
    op.create_check_constraint(
        op.f(_NAME), _TABLE, f"event_type IN ({', '.join(f"'{value}'" for value in values)})"
    )


def upgrade() -> None:
    _allow((*_OLD[:2], "sources", *_OLD[2:]))


def downgrade() -> None:
    """The sources of saved messages stay, and the older app does not read them. The events of a
    day are deleted, because a stream cannot have a gap: the whole run counts as expired."""
    op.execute(
        "UPDATE agent_runs SET events_deleted_at = now() WHERE finished_at IS NOT NULL"
        " AND id IN (SELECT run_id FROM agent_run_events WHERE event_type = 'sources')"
    )
    op.execute(
        "DELETE FROM agent_run_events WHERE run_id IN"
        " (SELECT id FROM agent_runs WHERE events_deleted_at IS NOT NULL)"
    )
    op.execute("DELETE FROM agent_run_events WHERE event_type = 'sources'")
    _allow(_OLD)
