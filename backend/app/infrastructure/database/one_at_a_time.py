"""A backup and a migration never run at the same time, and never two of them (ADR 0016).

pg_dump holds a light lock on every table until its end. A migration that needs a heavy one would
wait for it, and everybody who uses the app would wait behind the migration.

The lock belongs to a connection to the database. When its program dies, it is gone.
"""

from app.common.exceptions import AppError

# Any number, as long as nobody else in this database uses it: "fops" in ASCII.
LOCK = 0x666F7073
# How long a migration waits for a lock on a table. Everybody else waits behind it.
LOCK_WAIT = "5s"
TAKE = f"SELECT pg_try_advisory_lock({LOCK})"


class SomebodyElseError(AppError):
    default_code = "BACKUP_OR_MIGRATION_RUNS"
    default_message = "A backup or a migration of this database is running. Try again later."
