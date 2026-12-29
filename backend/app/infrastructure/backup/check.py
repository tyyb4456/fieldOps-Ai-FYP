"""Whether a backup is good (ADR 0016). Only then it counts.

pg_restore alone is not enough: it missed 22 of 25 single changed bits, and its list still looked
right when the end of the file was missing. The encryption notices both. And that something can be
read does not say that it can be restored, so once a day it is.
"""

from collections.abc import Collection
from contextlib import suppress

import psycopg
from psycopg import sql

from app.domain.backups import BackupError, BackupProblem
from app.infrastructure.backup.folder import BackupFolder, Contents
from app.infrastructure.backup.postgres import Address, PostgresTools
from app.infrastructure.database.rights import EMPTY_DATABASE

_TABLES = """
    SELECT schemaname, tablename FROM pg_tables
    WHERE schemaname NOT IN ('pg_catalog', 'information_schema') ORDER BY 1, 2
"""
# The only comment is the one of the extension "vector", and only a superuser may write it.
RESTORE = (
    *("--format=custom", "--exit-on-error", "--single-transaction", "--no-owner"),
    "--no-comments",
)


class CannotTryError(Exception):
    """There is no space for a second database, or no right to make one."""


class DamagedFileError(BackupError):
    """One file of the app in the backups. Everything else can be good."""

    def __init__(self, key: str, sha256: str, text: str) -> None:
        self.key = key
        self.sha256 = sha256
        super().__init__(BackupProblem.DAMAGED, text)


def count_rows(connection: psycopg.Connection) -> dict[str, int]:
    """Of every table, with its schema."""
    found = {}
    for schema, table in connection.execute(_TABLES).fetchall():
        query = sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(schema, table))
        row = connection.execute(query).fetchone()
        found[f"{schema}.{table}"] = int(row[0]) if row else 0
    return found


def read_everything(
    folder: BackupFolder,
    tools: PostgresTools,
    at: Address,
    contents: Contents,
    *,
    files: bool,
    new: Collection[str] = (),
) -> None:
    """Reads it from the disk to its end. ``files``: also those of the app that were copied for an
    earlier backup. ``at`` is only for the tools: they connect to nothing here."""
    tools.feed(
        at,
        "pg_restore",
        "--format=custom",
        f"--file={tools.nowhere}",
        content=folder.database(contents.id),
    )
    for key, file in contents.files.items():
        if files or key in new:
            try:
                for _ in folder.file(key, file.sha256):
                    pass
            except BackupError as error:
                if error.problem is not BackupProblem.DAMAGED:
                    raise
                raise DamagedFileError(key, file.sha256, error.text) from None
        elif folder.place_of(key, file.sha256) is None:
            raise BackupError(BackupProblem.DAMAGED, "A file of the backup is missing.")


def _test_database(at: Address) -> Address:
    return at.other(f"{at.database[:56]}_check")


def drop_test_database(at: Address) -> None:
    """Of a program that was killed. It is as large as the real one. Only for who holds the lock."""
    drop = sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)")
    with at.connect(autocommit=True) as connection, suppress(psycopg.errors.InsufficientPrivilege):
        connection.execute(drop.format(sql.Identifier(_test_database(at).database)))


def _template(connection: psycopg.Connection) -> str:
    """On a server the user of the backups may not add the extension "vector", so it takes a copy
    of the empty database that has it."""
    found = connection.execute(
        "SELECT FROM pg_database WHERE datname = %s AND datistemplate", (EMPTY_DATABASE,)
    ).fetchone()
    return "template0" if found is None else EMPTY_DATABASE


def try_to_restore(
    folder: BackupFolder, tools: PostgresTools, at: Address, contents: Contents
) -> None:
    """Into a database of its own on the same server, which is deleted afterwards."""
    check = _test_database(at)
    create = sql.SQL("CREATE DATABASE {} TEMPLATE {}")
    try:
        with at.connect(autocommit=True) as connection:
            template = sql.Identifier(_template(connection))
            connection.execute(create.format(sql.Identifier(check.database), template))
    except psycopg.errors.InsufficientPrivilege as error:
        raise CannotTryError from error
    try:
        restore_database(folder, tools, check, contents)
    except BackupError as error:
        if "No space left" in error.text:
            raise CannotTryError from error
        if error.problem is BackupProblem.TOOLS:
            raise BackupError(BackupProblem.CANNOT_BE_RESTORED, error.text) from error
        raise
    finally:
        drop_test_database(at)


def restore_database(
    folder: BackupFolder, tools: PostgresTools, into: Address, contents: Contents
) -> None:
    """All of it, or nothing. The database has to be empty. Every table must have its rows."""
    tools.feed(
        into,
        "pg_restore",
        *RESTORE,
        f"--dbname={into.database}",
        content=folder.database(contents.id),
    )
    with into.connect() as connection:
        found = count_rows(connection)
    if found != dict(contents.rows):
        different = sorted(
            table
            for table in found.keys() | contents.rows.keys()
            if found.get(table) != contents.rows.get(table)
        )
        raise BackupError(
            BackupProblem.CANNOT_BE_RESTORED,
            f"These tables have other rows than at the backup: {', '.join(different)}.",
        )
