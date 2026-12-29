"""``python -m app.commands backup``, ``restore`` and ``check-files`` (ADR 0016).

    uv run python -m app.commands backup new-key --to PATH    # once; keep two copies elsewhere
    uv run python -m app.commands backup                      # one now
    uv run python -m app.commands backup --before-release
    uv run python -m app.commands backup --watch              # a program of the server
    uv run python -m app.commands backup list
    uv run python -m app.commands backup check [ID]           # reads it to its end
    uv run python -m app.commands restore newest              # or an ID; into an empty place
    uv run python -m app.commands restore finish              # after the workers have started
    uv run python -m app.commands restore files               # only what is missing in the folder
    uv run python -m app.commands check-files --read-all

What to do and when is in ``guides/restore-a-backup.md``.
"""

import argparse
import logging
import signal
import sys
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, NoReturn

from sqlalchemy import Engine, select
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings
from app.domain.backups import (
    MOST_HOURS_BETWEEN,
    BackupError,
    BackupKind,
    BackupProblem,
    is_due,
)
from app.domain.retention.rules import HALF_FILE_HOURS
from app.infrastructure.backup.check import read_everything
from app.infrastructure.backup.folder import BackupFolder, SavedBackup
from app.infrastructure.backup.make import BackupMaker, MadeBackup
from app.infrastructure.backup.postgres import Address, PostgresTools
from app.infrastructure.backup.restore import ErasedAgain, NotEmptyError, Restorer
from app.infrastructure.backup.sealed import KeyFileError, Keys, new_key_file
from app.infrastructure.backup.settle import (
    NotSettledError,
    open_restore,
    release,
    still_to_do,
)
from app.infrastructure.backup.written_down import WrittenDown
from app.infrastructure.database.engine import build_engine, build_session_factory
from app.infrastructure.database.migrations import knows
from app.infrastructure.database.models import Erasure
from app.infrastructure.database.one_at_a_time import SomebodyElseError
from app.infrastructure.execution.signs import (
    BACKUP,
    BACKUP_FAILED,
    BACKUP_TRIED,
    LOST_FILES,
    Signs,
    seen,
)
from app.infrastructure.observability.outages import Outage
from app.infrastructure.storage.inventory import compare, expected_files, half_written
from app.workers.jobs import EVENT_JOBS, REGULAR_JOBS, Services
from app.workers.workflow import LIFECYCLE_EVENTS

logger = logging.getLogger(__name__)

LOOKS_EVERY_S = 60.0
FEW = 10


def add_parsers(commands: Any) -> None:
    backup = commands.add_parser(
        "backup", help="save the database and the files, and check that it can be read again"
    )
    backup.add_argument(
        "what", nargs="?", choices=("now", "list", "check", "new-key"), default="now"
    )
    backup.add_argument("id", nargs="?", default="newest", help="for check: which one")
    backup.add_argument(
        "--before-release", action="store_true", help="it is also restored once, as a test"
    )
    backup.add_argument(
        "--watch",
        action="store_true",
        help=f"keep running, and make one every {MOST_HOURS_BETWEEN} hours",
    )
    backup.add_argument("--to", type=Path, help="for new-key: the new file")

    restore = commands.add_parser(
        "restore", help="bring everything back into an empty database and an empty folder"
    )
    restore.add_argument(
        "what", help="newest, the ID of a backup, finish (at the end), or files (only those lost)"
    )
    restore.add_argument(
        "--only-look",
        action="store_true",
        help="say whether this version of the app can use the backup, and change nothing",
    )
    restore.add_argument(
        "--empty-redis", action="store_true", help="delete the old messages in Redis"
    )
    restore.add_argument(
        "--wait", type=int, default=300, help="for finish: so many seconds for the old work"
    )

    files = commands.add_parser(
        "check-files", help="find rows without their files, and files without a row"
    )
    files.add_argument(
        "--read-all", action="store_true", help="compare the contents too, and not only the sizes"
    )


def _folder(settings: Settings) -> BackupFolder:
    if settings.backup_folder is None or settings.backup_key_file is None:
        raise BackupError(
            BackupProblem.KEY, "BACKUP_FOLDER and BACKUP_KEY_FILE must be set for this."
        )
    try:
        return BackupFolder(settings.backup_folder, Keys.read(settings.backup_key_file))
    except KeyFileError as error:
        raise BackupError(BackupProblem.KEY, str(error)) from None


def _tools(settings: Settings) -> PostgresTools:
    return PostgresTools(settings.pg_tools_container)


def _size(size: float) -> str:
    return f"{size / 1e9:.1f} GB" if size >= 1e9 else f"{size / 1e6:.1f} MB"


def run_backup(options: argparse.Namespace, settings: Settings) -> int:
    try:
        if options.what == "new-key":
            return _new_key(options.to)
        if options.what == "list":
            return _list(settings, _folder(settings))
        if options.what == "check":
            return _check(settings, options.id)
        program = BackupProgram(settings)
        _tidy_up_when_stopped()
        try:
            if options.watch:
                program.run_forever()
            made = program.make(BackupKind.RELEASE if options.before_release else None)
        finally:
            program.close()
        _show(made)
    except KeyboardInterrupt:
        print("\nStopped. There is no new backup.", file=sys.stderr)
        return 1
    except (BackupError, SomebodyElseError) as error:
        print(f"There is no new backup. {error}", file=sys.stderr)
        return 1
    return 0


def _tidy_up_when_stopped() -> None:
    """A server stops its programs with SIGTERM. Without this, half a backup, a container and the
    database of the test would stay."""

    def stop(*_: object) -> NoReturn:
        raise KeyboardInterrupt

    # Only the main thread of a program may do this, and a test calls it from anywhere.
    if threading.current_thread() is threading.main_thread():
        signal.signal(signal.SIGTERM, stop)


def _new_key(path: Path | None) -> int:
    if path is None:
        print("Say where: backup new-key --to PATH", file=sys.stderr)
        return 2
    try:
        key = new_key_file(path)
    except OSError as error:
        print(f"The key was not made ({type(error).__name__}). Is there a file?", file=sys.stderr)
        return 1
    print(
        f"The key {key.fingerprint.hex()} is in {path}.\n"
        "Keep two copies of this file, not on this computer and not next to the backups.\n"
        "Without it nobody can ever open a backup."
    )
    return 0


def _too_new(settings: Settings, backup: SavedBackup) -> str:
    """Empty, or what to say about one that a newer version of the app has made."""
    revision = str(backup.details["revision"])
    return "" if knows(settings, revision) else f"too new for this version of the app ({revision})"


def _list(settings: Settings, folder: BackupFolder) -> int:
    backups = folder.backups()
    for backup in backups:
        details = backup.details
        too_new = _too_new(settings, backup)
        print(
            f"{backup.id}  until {backup.info.data_until:%Y-%m-%d %H:%M} UTC"
            f"  {backup.info.kind.value:<8}"
            f"  database {_size(details['database_bytes'])}"
            f"  {details['files']} files, {_size(details['files_bytes'])}"
            f"{'  was restored in a test' if backup.info.was_restored else ''}"
            f"{f'  {too_new}' if too_new else ''}"
        )
    if not backups:
        print("There is no backup.", file=sys.stderr)
    return 0 if backups else 1


def _check(settings: Settings, wanted: str) -> int:
    folder = _folder(settings)
    backup = folder.find(wanted)
    try:
        contents = folder.contents(backup.id)
        read_everything(folder, _tools(settings), Address.of(settings), contents, files=True)
    except BackupError as error:
        print(f"{backup.id} is NOT good. {error}", file=sys.stderr)
        return 1
    print(f"{backup.id} is good: read to its end, with {len(contents.files)} files.")
    if contents.missing_files:
        print(f"{len(contents.missing_files)} files were lost before it was made.")
    return 0


def _show(made: MadeBackup) -> None:
    print(
        f"{made.backup.id}: everything until {made.backup.info.data_until:%Y-%m-%d %H:%M} UTC."
        f" {made.copied_files} new files, {len(made.deleted)} old backups deleted."
    )
    if made.was_restored:
        print("It was also restored once, as a test.")
    if made.files.lost:
        print(f"{made.files.lost} files are lost in the folder of the app. Look: check-files")


class BackupProgram:
    """Makes backups, and says in the database how it went, for the state (ADR 0016).

    It is a program of its own. Beat and the workers can be away exactly when a backup matters, and
    no worker needs the key or the right to read every table.
    """

    def __init__(
        self,
        settings: Settings,
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._settings = settings
        self._clock = clock
        self._engine: Engine = build_engine(settings)
        self._sessions: sessionmaker[Session] = build_session_factory(self._engine)
        self._signs = Signs(self._sessions)
        self._outage = Outage(
            logger, "a backup did not work", "backups work again", level=logging.ERROR
        )
        self._last_failure: datetime | None = None

    def close(self) -> None:
        self._engine.dispose()

    def make(self, kind: BackupKind | None = None) -> MadeBackup:
        """Raises ``BackupError`` or ``SomebodyElseError``, after it was noted."""
        settings = self._settings
        try:
            maker = BackupMaker(
                at=Address.of(settings),
                folder=_folder(settings),
                storage=settings.storage_folder,
                tools=_tools(settings),
                keep_days=settings.backup_keep_days,
            )
            started = time.perf_counter()
            made = maker.make(
                kind or BackupKind.REGULAR, last_tried=self._last_tried(), now=self._clock()
            )
        except SomebodyElseError:
            raise  # It waits, and nothing is wrong.
        except Exception as error:
            self._note(error)
            raise
        self._last_failure = None
        self._outage.worked()
        self._signs.set(BACKUP, at=made.backup.info.data_until)
        self._signs.set(LOST_FILES, value=made.files.lost)
        self._signs.remove(BACKUP_FAILED)
        if made.was_restored:
            self._signs.set(BACKUP_TRIED)
        logger.info(
            "a backup was made",
            extra={
                "backup": made.backup.id,
                "kind": made.backup.info.kind.value,
                "seconds": round(time.perf_counter() - started, 1),
                "n": made.copied_files,
            },
        )
        return made

    def _note(self, error: Exception) -> None:
        problem = error.problem if isinstance(error, BackupError) else BackupProblem.UNEXPECTED
        self._last_failure = self._clock()
        self._signs.set(BACKUP_FAILED, value=int(problem))
        self._outage.failed(error, problem=problem.name)

    def _last_tried(self) -> datetime | None:
        """Unknown means: try it."""
        try:
            with self._sessions() as session:
                found = seen(session).get(BACKUP_TRIED)
        except Exception:
            return None
        return None if found is None else found[0]

    def look(self) -> bool:
        """Makes one when it is time. True: it did."""
        newest = None
        try:
            backups = _folder(self._settings).backups()
        except BackupError as error:
            self._note(error)
            raise
        if backups:
            newest = backups[0].info.data_until
            # Again each time, so the state notices when somebody has emptied the folder.
            self._signs.set(BACKUP, at=newest)
        else:
            self._signs.remove(BACKUP)
        every = timedelta(hours=self._settings.backup_every_hours)
        if not is_due(newest, self._last_failure, every=every, now=self._clock()):
            return False
        self.make()
        return True

    def run_forever(self) -> NoReturn:
        """Until Ctrl+C. Nothing that goes wrong ends it."""
        logger.info("the backup program has started")
        while True:
            try:
                self.look()
            except SomebodyElseError:
                logger.info("a backup waits for a migration or another backup")
            except Exception:  # noqa: S110 - it was noted, and comes again in 15 minutes
                pass
            time.sleep(LOOKS_EVERY_S)


# --- Restoring ------------------------------------------------------------------------------


def run_restore(options: argparse.Namespace, settings: Settings) -> int:
    try:
        if options.what == "finish":
            return _finish(settings, wait_s=options.wait)
        if options.only_look:
            return _look_at(settings, _folder(settings), options.what)
        restorer = Restorer(
            settings=settings,
            folder=_folder(settings),
            tools=_tools(settings),
            workflow_events=LIFECYCLE_EVENTS,
        )
        if options.what == "files":
            return _bring_lost_files(settings, restorer)
        return _restore(restorer, options.what, empty_redis=options.empty_redis)
    except (BackupError, NotEmptyError, NotSettledError) as error:
        print(error, file=sys.stderr)
        return 1
    except Exception as error:  # The operator needs a clear line and an exit code.
        logger.exception("a restore did not work")
        print(
            f"It broke off ({type(error).__name__}). Do NOT start the app with this database. Make"
            " a new, empty one, and use the same command again.",
            file=sys.stderr,
        )
        return 1


def _look_at(settings: Settings, folder: BackupFolder, wanted: str) -> int:
    """Before the app is stopped for it."""
    backup = folder.find(wanted)
    # The key fits, and the backup is not from another place.
    folder.contents(backup.id)
    if not (too_new := _too_new(settings, backup)):
        return 0
    fits = [one.id for one in folder.backups() if not _too_new(settings, one)]
    print(
        f"{backup.id} is {too_new}. Use a newer version, or"
        f" {f'the backup {fits[0]}, which is older' if fits else 'nothing: no other one fits'}.",
        file=sys.stderr,
    )
    return 1


def _restore(restorer: Restorer, wanted: str, *, empty_redis: bool) -> int:
    started = time.perf_counter()
    done = restorer.restore(wanted, empty_redis=empty_redis)
    hours = (datetime.now(UTC) - done.data_until) / timedelta(hours=1)
    print(
        f"\nDone in {time.perf_counter() - started:.0f} seconds. What was saved after"
        f" {done.data_until:%Y-%m-%d %H:%M} UTC is lost: {hours:.1f} hours.\n"
        f"{done.files} files are back, and {done.found.lost} are missing.\n"
        f"{done.settled.lost_events} events that were with a worker are sent again.\n"
        f"{done.erased.count} deletions that people have asked for were done again.\n"
        f"{_about_erasures(done.erased)}\n"
        "Next:\n"
        " 1. Start the dispatcher, beat and all workers. NOT the API yet.\n"
        " 2. python -m app.commands restore finish\n"
        " 3. Start the API and the program for the backups.\n"
        "Until step 2 is done, no email and no invitation is sent."
    )
    return 0


def _about_erasures(erased: ErasedAgain) -> str:
    said = ""
    if erased.waits_for:
        said += (
            f"These complaints are open again: {', '.join(erased.waits_for)}. An admin has to"
            " cancel them, and then their words are deleted too.\n"
        )
    if erased.not_written_down:
        said += (
            f"The database knows {erased.not_written_down} deletions that BACKUP_FOLDER does not."
            " Newer ones can be missing too. Is it the right folder?\n"
        )
    return said


def _erasures_that_are_missing(settings: Settings, sessions: sessionmaker[Session]) -> int:
    """Asked for, and not done in this database. What only waits for an open complaint was done."""
    if settings.backup_folder is None:
        raise BackupError(
            BackupProblem.FILES,
            "BACKUP_FOLDER must be set for this: it has the list of the people whose data must be"
            " deleted again.",
        )
    wanted = {one.id for one in WrittenDown(settings.backup_folder).all()}
    with sessions() as session:
        known = set(session.scalars(select(Erasure.id)))
    return len(wanted - known)


def _finish(settings: Settings, *, wait_s: int) -> int:
    """First everything that the lost hours would do again: reminders, and complaints that close by
    themselves. Then what waits to be sent is given to the admins."""
    engine = build_engine(settings)
    sessions = build_session_factory(engine)
    try:
        with sessions() as session:
            if open_restore(session) is None:
                raise NotSettledError("No restore is open, so there is nothing to finish.")
        if missing := _erasures_that_are_missing(settings, sessions):
            raise NotSettledError(
                f"{missing} deletions that people have asked for were not done again. Do NOT open"
                " the app. Make a new, empty database, and use 'restore' again."
            )
        services = Services.build(settings, session_factory=sessions)
        for job in REGULAR_JOBS:
            if job.tells_people:
                job.run(services)
        end = time.monotonic() + wait_s
        while left := _left(sessions):
            if time.monotonic() > end:
                raise NotSettledError(
                    f"Not finished: {', '.join(f'{n} {name}' for name, n in left.items())}. Do the"
                    " dispatcher and all workers run? Look at the state, and try it again."
                )
            time.sleep(2)
        released = release(sessions)
    finally:
        engine.dispose()
    print(
        f"The restore is finished. {released.emails} emails and {released.invitations} invitations"
        " may have been sent before the loss. Admins see them in the app, and decide whether to"
        " send them again."
    )
    return 0


def _left(sessions: sessionmaker[Session]) -> dict[str, int]:
    with sessions() as session:
        return still_to_do(session, {*EVENT_JOBS, *LIFECYCLE_EVENTS}, LIFECYCLE_EVENTS)


def _bring_lost_files(settings: Settings, restorer: Restorer) -> int:
    """For a folder that has lost files while the database is fine."""
    contents = restorer.folder.contents(restorer.folder.find("newest").id)
    engine = build_engine(settings)
    with engine.connect() as connection:
        expected = expected_files(connection)
    engine.dispose()
    found = compare(expected, settings.storage_folder, read_all=True)
    lost = (*found.missing, *found.damaged)
    known = [key for key in lost if key in contents.files]
    written = restorer.bring_files(contents, known, damaged=found.damaged)
    print(f"{written} files are back. {len(lost) - len(known)} are in no backup.")
    return 0 if len(known) == len(lost) else 1


# --- Rows and files -------------------------------------------------------------------------


def check_files(settings: Settings, *, read_all: bool) -> int:
    engine = build_engine(settings)
    try:
        with engine.connect() as connection:
            expected = expected_files(connection)
        found = compare(expected, settings.storage_folder, read_all=read_all)
        halves = half_written(settings.storage_folder, older_than_s=HALF_FILE_HOURS * 3600)
        Signs(build_session_factory(engine)).set(LOST_FILES, value=found.lost)
    finally:
        engine.dispose()
    print(f"{found.expected} files should be there.")
    for name, keys in (
        ("are missing", found.missing),
        ("have another size or content", found.damaged),
        ("have no row in the database", found.without_row),
        ("were only half written", tuple(path.name for path in halves)),
    ):
        print(f"{len(keys)} {name}")
        for key in keys[:FEW]:
            print(f"  {key}")
        if len(keys) > FEW:
            print(f"  and {len(keys) - FEW} more")
    return 1 if found.lost else 0
