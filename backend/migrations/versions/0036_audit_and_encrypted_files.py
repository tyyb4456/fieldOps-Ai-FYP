"""Audit entries cannot be changed or deleted (ADR 0016), and a reason for encrypted files.

The database refuses it, also for direct SQL. An entry may be deleted only when it is older than
36 months, for the regular job of Phase 12, Part G. So that job needs no way around the trigger,
and nobody can make an entry older, because it cannot be changed.

The owner of the table can still switch a trigger off. A second database user follows with the
package for a server (Phase 12, Part I).

A later migration that must correct audit entries has to say so openly:
``ALTER TABLE audit_events DISABLE TRIGGER USER``, and ``ENABLE`` after it.

Revision ID: 0036
Revises: 0035
"""

from alembic import op

revision = "0036"
down_revision = "0035"
branch_labels = None
depends_on = None

_FILES = "evidence_items"
_REFUSAL = "ck_evidence_items_refusal"


def _allow(*reasons: str) -> None:
    op.drop_constraint(op.f(_REFUSAL), _FILES, type_="check")
    op.create_check_constraint(
        op.f(_REFUSAL), _FILES, f"refusal IN ({', '.join(f"'{one}'" for one in reasons)})"
    )


def upgrade() -> None:
    op.execute(
        """
        CREATE FUNCTION keep_audit_events() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'DELETE' AND OLD.created_at < now() - interval '36 months' THEN
                RETURN OLD;
            END IF;
            RAISE EXCEPTION 'audit entries cannot be changed or deleted'
                USING ERRCODE = 'insufficient_privilege';
        END
        $$
        """
    )
    op.execute(
        "CREATE TRIGGER keep_rows BEFORE UPDATE OR DELETE ON audit_events"
        " FOR EACH ROW EXECUTE FUNCTION keep_audit_events()"
    )
    # TRUNCATE does not look at single rows.
    op.execute(
        "CREATE TRIGGER keep_table BEFORE TRUNCATE ON audit_events"
        " FOR EACH STATEMENT EXECUTE FUNCTION keep_audit_events()"
    )
    _allow("virus", "file_missing", "encrypted")


def downgrade() -> None:
    # The older app does not know the reason. The content of the file is gone in both cases.
    op.execute("UPDATE evidence_items SET refusal = 'file_missing' WHERE refusal = 'encrypted'")
    _allow("virus", "file_missing")
    op.execute("DROP TRIGGER keep_table ON audit_events")
    op.execute("DROP TRIGGER keep_rows ON audit_events")
    op.execute("DROP FUNCTION keep_audit_events()")
