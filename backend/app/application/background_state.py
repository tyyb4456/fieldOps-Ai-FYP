"""What is a problem in the background work, from which number on, and how serious (ADR 0016).

Only rules. ``app.infrastructure.background_state`` asks the database and Redis, and
``guides/when-something-is-wrong.md`` says what to do first for each alert.

One problem gives one alert. Without Redis no worker can get a task, so then nothing is said about
workers, beat and what hangs. And waiting is no problem by itself: for a planned time, for a
person, or for something that is switched off.
"""

from collections.abc import Collection, Iterator, Mapping
from dataclasses import dataclass, field
from datetime import timedelta
from enum import StrEnum

_MINUTE = timedelta(minutes=1)
_HOUR = timedelta(hours=1)
_DAY = timedelta(days=1)


class Level(StrEnum):
    OK = "ok"
    WARNING = "warning"
    CRITICAL = "critical"


class AlertCode(StrEnum):
    """Also the headings of the guide."""

    DATABASE_AWAY = "database_away"
    REDIS_AWAY = "redis_away"
    NOT_KNOWN = "not_known"
    DISPATCHER_SILENT = "dispatcher_silent"
    BEAT_SILENT = "beat_silent"
    QUEUE_WITHOUT_WORKER = "queue_without_worker"
    EVENTS_WAIT = "events_wait"
    WORKFLOW_GIVEN_UP = "workflow_given_up"
    WORKFLOW_STALLED = "workflow_stalled"
    TASKS_FAILED = "tasks_failed"
    REGULAR_JOB_LATE = "regular_job_late"
    WORK_HANGS = "work_hangs"
    EMAILS_REFUSED = "emails_refused"
    SCANNER_AWAY = "scanner_away"
    SIGNATURES_OLD = "signatures_old"
    BACKUP_OLD = "backup_old"
    FILES_MISSING = "files_missing"
    RESTORE_OPEN = "restore_open"
    DELETION_STOPPED = "deletion_stopped"
    ERASURE_OPEN = "erasure_open"


class Work(StrEnum):
    """What waits for a worker."""

    EMAILS = "emails"
    INVITATIONS = "invitations"
    IMPORTS = "imports"
    DOCUMENTS = "documents"
    FILE_CHECKS = "file_checks"


@dataclass(frozen=True, slots=True)
class Limit:
    """A problem is what is more than this. None: it never gets this serious."""

    warning: timedelta | None
    critical: timedelta | None = None

    def level(self, age: timedelta) -> tuple[Level, timedelta] | None:
        if self.critical is not None and age > self.critical:
            return Level.CRITICAL, self.critical
        if self.warning is not None and age > self.warning:
            return Level.WARNING, self.warning
        return None


DISPATCHER_SILENT = Limit(None, 2 * _MINUTE)
BEAT_SILENT = Limit(None, 3 * _MINUTE)
QUEUE_SILENT = Limit(None, 5 * _MINUTE)
# This worker does one job at a time, and one can take ten minutes.
SLOW_QUEUE_SILENT = Limit(12 * _MINUTE, 30 * _MINUTE)
EVENTS_WAIT = Limit(5 * _MINUTE, 30 * _MINUTE)
# After five minutes the reconciler has sent it on already.
WORKFLOW_STALLED = Limit(10 * _MINUTE)
WORK_HANGS: Mapping[Work, Limit] = {
    # They are tried for about an hour.
    Work.EMAILS: Limit(2 * _HOUR),
    Work.INVITATIONS: Limit(2 * _HOUR),
    Work.IMPORTS: Limit(30 * _MINUTE),
    Work.DOCUMENTS: Limit(_HOUR),
    Work.FILE_CHECKS: Limit(2 * _HOUR),
}
# Even when the next try is planned.
EMAIL_TOO_LONG = _DAY
SIGNATURES_OLD = Limit(3 * _DAY, 7 * _DAY)
# There is one every 4 hours, and at most 6 hours may be lost (ADR 0016).
BACKUP_OLD = Limit(5 * _HOUR, 6 * _HOUR)
# One each day is really restored, as a test.
RESTORE_TEST_OLD = Limit(2 * _DAY)
RESTORE_OPEN = Limit(10 * _MINUTE, 4 * _HOUR)
# People were promised that. The part at Clerk can take some tries.
ERASURE_OPEN = Limit(_HOUR, 3 * _DAY)
FAILED_TASKS_CRITICAL = 10
REFUSED_EMAILS = 5


@dataclass(frozen=True, slots=True, kw_only=True)
class Hanging:
    count: int
    oldest: timedelta


@dataclass(frozen=True, slots=True, kw_only=True)
class Facts:
    """What was seen. A question without an answer in time is in ``not_known``."""

    database: bool = True
    redis: bool = True
    not_known: tuple[str, ...] = ()
    # Since the last sign. None: never seen.
    dispatcher: timedelta | None = None
    beat: timedelta | None = None
    queues: Mapping[str, timedelta | None] = field(default_factory=dict)
    # Those that may be silent for longer.
    slow_queues: Collection[str] = ()
    # Since the last good run, and when that is too long ago.
    regular_jobs: Mapping[str, tuple[timedelta | None, timedelta]] = field(default_factory=dict)
    # Events that should have been sent already.
    events: Hanging | None = None
    failed_tasks: Mapping[str, int] = field(default_factory=dict)
    failed_workflows: int = 0
    stalled_workflows: Hanging | None = None
    hanging: Mapping[Work, Hanging] = field(default_factory=dict)
    refused_emails: int = 0
    # Whether files are scanned by something that says how it is.
    has_scanner: bool = False
    scanner: timedelta | None = None
    signatures_days: int | None = None
    # Whether this server must have backups. How old the data in the newest one is, and why the last
    # try did not work.
    has_backups: bool = False
    backup: timedelta | None = None
    backup_problem: str | None = None
    restore_test: timedelta | None = None
    # Files that people cannot open, at the last look.
    lost_files: int = 0
    # Since the database was brought back, while nobody has finished it.
    open_restore: timedelta | None = None
    # Why old data is not deleted, although it is switched on.
    deletion_stopped: tuple[str, ...] = ()
    # Somebody has asked for the deletion of their data, and it is not done everywhere.
    erasures: Hanging | None = None
    # Normal waiting, and what is switched off. Only to look at.
    waits: Mapping[str, int] = field(default_factory=dict)
    switched_off: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True, kw_only=True)
class Alert:
    code: AlertCode
    level: Level
    # Which queue, job or kind of work. Empty: there is only one.
    about: str = ""
    text: str


def spoken(age: timedelta | None) -> str:
    if age is None:
        return "never"
    minutes = age / _MINUTE
    if minutes < 2:
        return f"{int(age.total_seconds())} seconds"
    if age < 2 * _HOUR:
        return f"{int(minutes)} minutes"
    if age < 2 * _DAY:
        return f"{int(age / _HOUR)} hours"
    return f"{age.days} days"


def _silent(
    code: AlertCode, who: str, age: timedelta | None, limit: Limit, about: str = ""
) -> Iterator[Alert]:
    if age is None:
        worst = Level.WARNING if limit.critical is None else Level.CRITICAL
        yield Alert(code=code, level=worst, about=about, text=f"{who} was never seen.")
    elif found := limit.level(age):
        level, allowed = found
        text = f"{who} was last seen {spoken(age)} ago. The limit is {spoken(allowed)}."
        yield Alert(code=code, level=level, about=about, text=text)


def _too_old(
    code: AlertCode, what: str, found: Hanging | None, limit: Limit, about: str = ""
) -> Iterator[Alert]:
    if found is not None and (over := limit.level(found.oldest)):
        level, allowed = over
        text = (
            f"{what}: {found.count}, the oldest for {spoken(found.oldest)}."
            f" The limit is {spoken(allowed)}."
        )
        yield Alert(code=code, level=level, about=about, text=text)


def _alerts(facts: Facts) -> Iterator[Alert]:
    if not facts.redis:
        yield Alert(
            code=AlertCode.REDIS_AWAY,
            level=Level.CRITICAL,
            text="Redis cannot be reached. No worker gets a task, and there are no limits for one"
            " person. Nothing is known about workers and beat.",
        )
    if not facts.database:
        yield Alert(
            code=AlertCode.DATABASE_AWAY,
            level=Level.CRITICAL,
            text="The database cannot be reached. Nothing works, and nothing else is known.",
        )
        return
    for question in facts.not_known:
        yield Alert(
            code=AlertCode.NOT_KNOWN,
            level=Level.WARNING,
            about=question,
            text=f"There was no answer in time about: {question}.",
        )
    signs_known = "signs" not in facts.not_known
    dispatcher = list(
        _silent(AlertCode.DISPATCHER_SILENT, "The dispatcher", facts.dispatcher, DISPATCHER_SILENT)
        if signs_known
        else ()
    )
    yield from dispatcher
    if facts.failed_workflows:
        yield Alert(
            code=AlertCode.WORKFLOW_GIVEN_UP,
            level=Level.CRITICAL,
            text=f"Workflow runs that were given up: {facts.failed_workflows}.",
        )
    if count := sum(facts.failed_tasks.values()):
        names = ", ".join(f"{name} ({n})" for name, n in sorted(facts.failed_tasks.items()))
        yield Alert(
            code=AlertCode.TASKS_FAILED,
            level=Level.CRITICAL if count >= FAILED_TASKS_CRITICAL else Level.WARNING,
            text=f"Failed tasks: {count}. {names}.",
        )
    yield from _of_the_backups(facts, signs_known=signs_known)
    yield from _of_the_deletion(facts)
    if facts.refused_emails >= REFUSED_EMAILS:
        yield Alert(
            code=AlertCode.EMAILS_REFUSED,
            level=Level.WARNING,
            text=f"Emails that failed in the last hour: {facts.refused_emails}.",
        )
    if facts.redis:
        yield from _of_the_workers(facts, signs_known=signs_known, dispatcher_works=not dispatcher)


def _of_the_backups(facts: Facts, *, signs_known: bool) -> Iterator[Alert]:
    if facts.open_restore is not None and (found := RESTORE_OPEN.level(facts.open_restore)):
        yield Alert(
            code=AlertCode.RESTORE_OPEN,
            level=found[0],
            text=f"The database was brought back {spoken(facts.open_restore)} ago, and this is not"
            " finished. No email and no invitation is sent.",
        )
    if not signs_known or not facts.has_backups:
        return
    if facts.lost_files:
        yield Alert(
            code=AlertCode.FILES_MISSING,
            level=Level.WARNING,
            text=f"Files that the database expects and nobody can open: {facts.lost_files}.",
        )
    why = "" if facts.backup_problem is None else f" The last try: {facts.backup_problem}."
    if facts.backup is None:
        text = f"There is no backup.{why}"
        yield Alert(code=AlertCode.BACKUP_OLD, level=Level.CRITICAL, text=text)
    elif over := BACKUP_OLD.level(facts.backup):
        yield Alert(
            code=AlertCode.BACKUP_OLD,
            level=over[0],
            text=f"The newest backup is {spoken(facts.backup)} old."
            f" The limit is {spoken(over[1])}.{why}",
        )
    # Only when there are backups at all: then it is something else.
    elif facts.restore_test is None or RESTORE_TEST_OLD.level(facts.restore_test):
        yield Alert(
            code=AlertCode.BACKUP_OLD,
            level=Level.WARNING,
            about="restore test",
            text=f"The last time that a backup was restored as a test: {_ago(facts.restore_test)}.",
        )


def _of_the_deletion(facts: Facts) -> Iterator[Alert]:
    if facts.deletion_stopped:
        yield Alert(
            code=AlertCode.DELETION_STOPPED,
            level=Level.WARNING,
            text=f"Old data is not deleted: {'; '.join(facts.deletion_stopped)}.",
        )
    yield from _too_old(
        AlertCode.ERASURE_OPEN,
        "Deletions on request that are not done",
        facts.erasures,
        ERASURE_OPEN,
    )


def _ago(age: timedelta | None) -> str:
    return "never" if age is None else f"{spoken(age)} ago"


def _of_the_workers(facts: Facts, *, signs_known: bool, dispatcher_works: bool) -> Iterator[Alert]:
    """What only makes sense while there is a queue."""
    beat = list(
        _silent(AlertCode.BEAT_SILENT, "Beat", facts.beat, BEAT_SILENT) if signs_known else ()
    )
    yield from beat
    silent: set[str] = set()
    # Without beat nobody asks the workers, and one without work gives no sign.
    if signs_known and not beat:
        for queue, age in facts.queues.items():
            slow = queue in facts.slow_queues
            limit = SLOW_QUEUE_SILENT if slow else QUEUE_SILENT
            for alert in _silent(
                AlertCode.QUEUE_WITHOUT_WORKER, f"A worker for {queue}", age, limit, queue
            ):
                silent.add(queue)
                yield alert
        if "general" not in silent:
            for job, (last, allowed) in facts.regular_jobs.items():
                yield from _silent(
                    AlertCode.REGULAR_JOB_LATE, f"A good run of {job}", last, Limit(allowed), job
                )
    scanner_works = True
    if signs_known and facts.has_scanner and not beat and not silent & set(facts.slow_queues):
        for alert in _silent(
            AlertCode.SCANNER_AWAY, "The virus scanner", facts.scanner, Limit(12 * _MINUTE)
        ):
            scanner_works = False
            yield alert
    if facts.has_scanner and facts.signatures_days is not None:
        days = timedelta(days=facts.signatures_days)
        if found := SIGNATURES_OLD.level(days):
            text = f"The virus signatures are {facts.signatures_days} days old."
            yield Alert(code=AlertCode.SIGNATURES_OLD, level=found[0], text=text)
            scanner_works = scanner_works and found[0] is not Level.CRITICAL
    if dispatcher_works:
        yield from _too_old(
            AlertCode.EVENTS_WAIT, "Events that should be sent", facts.events, EVENTS_WAIT
        )
    if silent or beat:
        return  # It hangs because nobody works on it.
    yield from _too_old(
        AlertCode.WORKFLOW_STALLED,
        "Workflow runs that do not go on",
        facts.stalled_workflows,
        WORKFLOW_STALLED,
    )
    for work, found_work in facts.hanging.items():
        if work in (Work.DOCUMENTS, Work.FILE_CHECKS) and not scanner_works:
            continue
        name = work.value.replace("_", " ")
        yield from _too_old(
            AlertCode.WORK_HANGS, f"Work that hangs, {name}", found_work, WORK_HANGS[work], work
        )


def alerts(facts: Facts) -> tuple[Alert, ...]:
    """The serious ones first."""
    return tuple(sorted(_alerts(facts), key=lambda one: one.level is not Level.CRITICAL))


def level_of(found: Collection[Alert]) -> Level:
    levels = {one.level for one in found}
    if Level.CRITICAL in levels:
        return Level.CRITICAL
    return Level.WARNING if levels else Level.OK
