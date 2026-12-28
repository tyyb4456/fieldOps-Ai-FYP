"""Steps for a migration of a big table while people work with it (ADR 0016).

The rules, with examples of what goes wrong, are in Doc 03 §13. ``test_migration_rules`` looks at
every migration after 0037.
"""

from collections.abc import Sequence

from alembic import op
from sqlalchemy import text


def create_index(
    name: str, table: str, columns: Sequence[str], *, where: str | None = None, unique: bool = False
) -> None:
    """Without stopping anybody. It must be the only thing in its migration: it cannot be taken back
    together with others. When it breaks off, it leaves an index that is not valid, and the next try
    deletes that one first."""
    with op.get_context().autocommit_block():
        # It waits for old transactions, and holds nobody up while it does.
        op.execute("SET lock_timeout = 0")
        op.execute(f'DROP INDEX CONCURRENTLY IF EXISTS "{name}"')
        op.create_index(
            name,
            table,
            list(columns),
            unique=unique,
            postgresql_concurrently=True,
            postgresql_where=None if where is None else text(where),
        )
        op.execute("RESET lock_timeout")


def drop_index(name: str) -> None:
    with op.get_context().autocommit_block():
        op.execute("SET lock_timeout = 0")
        op.execute(f'DROP INDEX CONCURRENTLY IF EXISTS "{name}"')
        op.execute("RESET lock_timeout")
