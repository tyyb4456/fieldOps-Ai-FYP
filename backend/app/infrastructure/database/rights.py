"""Which user of the database of a server may do what (ADR 0016, decision 127).

``infra/server/postgres/users.sql`` makes the users. The rights to tables are given here, after each
migration, because only then all tables are there. A computer for development has one user for
everything, and nothing here changes that.

The triggers of ``audit_events`` keep its entries, but the owner of a table can switch them off. So
the programs that keep running are not the owner.
"""

from sqlalchemy import Connection, text

OWNER = "fieldops_owner"
APP = "fieldops_app"
BACKUP = "fieldops_backup"
# Has the extension "vector", which only a superuser may add. New databases are copies of it.
EMPTY_DATABASE = "fieldops_empty"

_SCHEMAS = "public, langgraph"
_GIVE = (
    # First everything back, so an old right does not stay. It is one transaction: nobody who
    # works meanwhile sees a moment without rights.
    f"REVOKE ALL ON ALL TABLES IN SCHEMA {_SCHEMAS} FROM {APP}, {BACKUP}",
    f"GRANT USAGE ON SCHEMA {_SCHEMAS} TO {APP}",
    f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA {_SCHEMAS} TO {APP}",
    f"GRANT USAGE ON ALL SEQUENCES IN SCHEMA {_SCHEMAS} TO {APP}",
    # The regular job deletes what is older than 36 months, and a trigger refuses the rest.
    f"REVOKE UPDATE ON public.audit_events FROM {APP}",
    # Only a migration changes these.
    f"REVOKE INSERT, UPDATE, DELETE ON public.alembic_version FROM {APP}",
    f"REVOKE INSERT, UPDATE, DELETE ON langgraph.checkpoint_migrations FROM {APP}",
    # It may read everything already. Here it says how the last backup went.
    f"GRANT INSERT, UPDATE, DELETE ON public.background_signs TO {BACKUP}",
)


def has_users(connection: Connection) -> bool:
    """Whether this is a server with users of its own."""
    found = connection.scalar(
        text("SELECT count(*) FROM pg_roles WHERE rolname IN (:app, :backup)"),
        {"app": APP, "backup": BACKUP},
    )
    return bool(found == 2)


def give_rights(connection: Connection) -> bool:
    """After each migration. False: there is only one user, who may do everything."""
    if not has_users(connection):
        return False
    for statement in _GIVE:
        connection.execute(text(statement))
    return True


def may_change_tables(connection: Connection) -> bool:
    return bool(
        connection.scalar(text("SELECT has_schema_privilege(current_user, 'public', 'CREATE')"))
    )


def can_switch_off_the_audit(connection: Connection) -> bool:
    """Whether the user of this connection could, in any way that PostgreSQL has."""
    return bool(
        connection.scalar(
            text(
                """
                SELECT rolsuper OR EXISTS (
                    SELECT FROM pg_class c
                    WHERE c.oid = to_regclass('public.audit_events')
                      AND pg_has_role(current_user, c.relowner, 'MEMBER')
                ) FROM pg_roles WHERE rolname = current_user
                """
            )
        )
    )
