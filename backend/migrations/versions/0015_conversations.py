"""Conversations: a version, the last activity, the agent's own ID, and one chat for each role.

Revision ID: 0015
Revises: 0014
"""

import sqlalchemy as sa
from alembic import op

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None

_TABLE = "conversations"
_BY_UPDATE = "ix_conversations_organization_id_created_by_user_id_updated_at"
_BY_ACTIVITY = "ix_conversations_by_activity"
# Name, linked item, and which rows count.
_ONE_ACTIVE = (
    (
        "uq_conversations_active_complaint",
        "linked_complaint_id",
        "scope = 'complaint' AND status = 'active' AND linked_complaint_id IS NOT NULL",
    ),
    (
        "uq_conversations_active_work_order",
        "linked_work_order_id",
        "scope = 'work_order' AND status = 'active'",
    ),
)


def _replace_unique_indexes(*role: str) -> None:
    for name, link, where in _ONE_ACTIVE:
        op.drop_index(name, table_name=_TABLE)
        op.create_index(
            name,
            _TABLE,
            ["organization_id", "created_by_user_id", *role, link],
            unique=True,
            postgresql_where=sa.text(where),
        )


def upgrade() -> None:
    op.add_column(_TABLE, sa.Column("version", sa.Integer(), server_default="1", nullable=False))
    op.alter_column(_TABLE, "version", server_default=None)
    op.add_column(
        _TABLE,
        sa.Column(
            "last_activity_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.execute("UPDATE conversations SET last_activity_at = updated_at")
    op.add_column(
        _TABLE,
        sa.Column(
            "agent_thread_id",
            sa.Uuid(),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
    )
    op.create_unique_constraint(
        op.f("uq_conversations_agent_thread_id"), _TABLE, ["agent_thread_id"]
    )
    _replace_unique_indexes("role_context")
    op.drop_index(op.f(_BY_UPDATE), table_name=_TABLE)
    op.create_index(
        _BY_ACTIVITY, _TABLE, ["organization_id", "created_by_user_id", "last_activity_at"]
    )


def downgrade() -> None:
    op.drop_index(_BY_ACTIVITY, table_name=_TABLE)
    op.create_index(
        op.f(_BY_UPDATE), _TABLE, ["organization_id", "created_by_user_id", "updated_at"]
    )
    # Before, a person had one active chat for all roles together. Only the last used one stays
    # active, and no chat is lost.
    op.execute(
        """
        UPDATE conversations SET status = 'closed' WHERE id IN (
            SELECT id FROM (
                SELECT id, row_number() OVER (
                    PARTITION BY organization_id, created_by_user_id, scope,
                        CASE scope WHEN 'complaint' THEN linked_complaint_id
                                   ELSE linked_work_order_id END
                    ORDER BY last_activity_at DESC, id
                ) AS place
                FROM conversations
                WHERE status = 'active'
                  AND ((scope = 'complaint' AND linked_complaint_id IS NOT NULL)
                       OR scope = 'work_order')
            ) AS ordered WHERE place > 1
        )
        """
    )
    _replace_unique_indexes()
    op.drop_constraint(op.f("uq_conversations_agent_thread_id"), _TABLE, type_="unique")
    op.drop_column(_TABLE, "agent_thread_id")
    op.drop_column(_TABLE, "last_activity_at")
    op.drop_column(_TABLE, "version")
