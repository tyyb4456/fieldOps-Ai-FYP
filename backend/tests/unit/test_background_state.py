"""When the state speaks, how serious it is, and when it is quiet (ADR 0016)."""

import re
import threading
from collections.abc import Callable, Mapping
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest

from app.api.health import BackgroundCheck
from app.application.background_state import (
    WORK_HANGS,
    AlertCode,
    Disk,
    Facts,
    Hanging,
    Level,
    Requests,
    Work,
    alerts,
    level_of,
    spoken,
)
from app.commands.state import EXIT_CODES, GUIDE, as_json, as_text
from app.common.exceptions import ServiceUnavailableError
from app.workers.jobs import EVENT_JOBS, REGULAR_JOBS, Queue
from app.workers.watched import expected_work

ROOT = Path(__file__).resolve().parents[3]
NOW = timedelta(seconds=1)
GB = 10**9
MINUTE, HOUR, DAY = timedelta(minutes=1), timedelta(hours=1), timedelta(days=1)
C = AlertCode
WARNING, CRITICAL = Level.WARNING, Level.CRITICAL

EXPECTED = expected_work()
GOOD = Facts(
    dispatcher=NOW,
    beat=NOW,
    queues=dict.fromkeys(EXPECTED.queues, NOW),
    slow_queues=EXPECTED.slow_queues,
    regular_jobs={name: (NOW, allowed) for name, allowed in EXPECTED.regular_jobs.items()},
    has_scanner=True,
    scanner=NOW,
    signatures_days=0,
    has_backups=True,
    backup=NOW,
    restore_test=NOW,
    api=NOW,
    requests=Requests(counted=1000, failed=2, counted_long=2000, slow=9),
    disks={"files": Disk(free=60 * GB, total=160 * GB)},
    certificate_days=60,
    # Normal waiting.
    waits={"workflows that wait for a person": 500},
    switched_off=("emails",),
)


def _found(facts: Facts) -> dict[tuple[AlertCode, str], Level]:
    return {(one.code, one.about): one.level for one in alerts(facts)}


def _queue(name: str) -> Callable[[timedelta], Facts]:
    return lambda age: replace(GOOD, queues={**GOOD.queues, name: age})


def _job(name: str) -> Callable[[timedelta], Facts]:
    allowed = EXPECTED.regular_jobs[name]
    return lambda age: replace(GOOD, regular_jobs={**GOOD.regular_jobs, name: (age, allowed)})


def _hangs(work: Work) -> Callable[[timedelta], Facts]:
    return lambda age: replace(GOOD, hanging={work: Hanging(count=2, oldest=age)})


# What is asked, the code, whom it is about, and from when on it speaks.
AGES: list[tuple[Callable[[timedelta], Facts], AlertCode, str, Mapping[Level, timedelta]]] = [
    (lambda age: replace(GOOD, dispatcher=age), C.DISPATCHER_SILENT, "", {CRITICAL: 2 * MINUTE}),
    (lambda age: replace(GOOD, beat=age), C.BEAT_SILENT, "", {CRITICAL: 3 * MINUTE}),
    (lambda age: replace(GOOD, api=age), C.API_SILENT, "", {CRITICAL: 2 * MINUTE}),
    (_queue("general"), C.QUEUE_WITHOUT_WORKER, "general", {CRITICAL: 5 * MINUTE}),
    (_queue("notifications"), C.QUEUE_WITHOUT_WORKER, "notifications", {CRITICAL: 5 * MINUTE}),
    (_queue("workflow"), C.QUEUE_WITHOUT_WORKER, "workflow", {CRITICAL: 5 * MINUTE}),
    (
        _queue("ingestion"),
        C.QUEUE_WITHOUT_WORKER,
        "ingestion",
        {WARNING: 12 * MINUTE, CRITICAL: 30 * MINUTE},
    ),
    (
        lambda age: replace(GOOD, events=Hanging(count=3, oldest=age)),
        C.EVENTS_WAIT,
        "",
        {WARNING: 5 * MINUTE, CRITICAL: 30 * MINUTE},
    ),
    (
        lambda age: replace(GOOD, stalled_workflows=Hanging(count=1, oldest=age)),
        C.WORKFLOW_STALLED,
        "",
        {WARNING: 10 * MINUTE},
    ),
    (_hangs(Work.EMAILS), C.WORK_HANGS, "emails", {WARNING: 2 * HOUR}),
    (_hangs(Work.INVITATIONS), C.WORK_HANGS, "invitations", {WARNING: 2 * HOUR}),
    (_hangs(Work.IMPORTS), C.WORK_HANGS, "imports", {WARNING: 30 * MINUTE}),
    (_hangs(Work.DOCUMENTS), C.WORK_HANGS, "documents", {WARNING: HOUR}),
    (_hangs(Work.FILE_CHECKS), C.WORK_HANGS, "file_checks", {WARNING: 2 * HOUR}),
    (lambda age: replace(GOOD, scanner=age), C.SCANNER_AWAY, "", {WARNING: 12 * MINUTE}),
    (
        lambda age: replace(GOOD, signatures_days=age.days),
        C.SIGNATURES_OLD,
        "",
        {WARNING: 3 * DAY, CRITICAL: 7 * DAY},
    ),
    (
        lambda age: replace(GOOD, backup=age),
        C.BACKUP_OLD,
        "",
        {WARNING: 5 * HOUR, CRITICAL: 6 * HOUR},
    ),
    (lambda age: replace(GOOD, restore_test=age), C.BACKUP_OLD, "restore test", {WARNING: 2 * DAY}),
    (
        lambda age: replace(GOOD, open_restore=age),
        C.RESTORE_OPEN,
        "",
        {WARNING: 10 * MINUTE, CRITICAL: 4 * HOUR},
    ),
    (
        lambda age: replace(GOOD, erasures=Hanging(count=2, oldest=age)),
        C.ERASURE_OPEN,
        "",
        {WARNING: HOUR, CRITICAL: 3 * DAY},
    ),
    *(
        (_job(job.name), C.REGULAR_JOB_LATE, job.name, {WARNING: job.late_after})
        for job in REGULAR_JOBS
    ),
]


def _failed(n: int) -> Facts:
    return replace(GOOD, requests=Requests(counted=1000, failed=n))


def _slow(n: int) -> Facts:
    return replace(GOOD, requests=Requests(counted_long=1000, slow=n))


NUMBERS: list[tuple[Callable[[int], Facts], AlertCode, Mapping[Level, int]]] = [
    (lambda n: replace(GOOD, failed_tasks={"x": n}), C.TASKS_FAILED, {WARNING: 1, CRITICAL: 10}),
    (lambda n: replace(GOOD, failed_workflows=n), C.WORKFLOW_GIVEN_UP, {CRITICAL: 1}),
    (lambda n: replace(GOOD, refused_emails=n), C.EMAILS_REFUSED, {WARNING: 5}),
    (lambda n: replace(GOOD, lost_files=n), C.FILES_MISSING, {WARNING: 1}),
    (_failed, C.API_ERRORS, {WARNING: 51, CRITICAL: 251}),
    (_slow, C.API_SLOW, {WARNING: 101, CRITICAL: 501}),
    (
        # The other way round: it speaks when the days get fewer.
        lambda n: replace(GOOD, certificate_days=60 - n),
        C.CERTIFICATE_ENDS,
        {WARNING: 47, CRITICAL: 58},
    ),
    (lambda n: replace(GOOD, deletion_stopped=("why",) * n), C.DELETION_STOPPED, {WARNING: 1}),
]
OTHERS = {C.DATABASE_AWAY, C.REDIS_AWAY, C.NOT_KNOWN, C.DISK_FULL}


def test_when_everything_works_it_is_quiet() -> None:
    assert alerts(GOOD) == ()
    assert level_of(()) is Level.OK


@pytest.mark.parametrize(
    ("facts", "code", "about", "limits"), AGES, ids=[f"{one[1]}-{one[2]}" for one in AGES]
)
def test_each_age_speaks_just_above_its_limit(
    facts: Callable[[timedelta], Facts],
    code: AlertCode,
    about: str,
    limits: Mapping[Level, timedelta],
) -> None:
    before: Level | None = None
    # Signatures are counted in days.
    more = DAY if code is C.SIGNATURES_OLD else NOW
    for level, limit in limits.items():
        assert _found(facts(limit)).get((code, about)) is before
        assert _found(facts(limit + more)) == {(code, about): level}
        before = level
    # The problem is over.
    assert _found(facts(NOW)) == {}


@pytest.mark.parametrize(("facts", "code", "limits"), NUMBERS, ids=[one[1] for one in NUMBERS])
def test_each_number_speaks_from_its_limit_on(
    facts: Callable[[int], Facts], code: AlertCode, limits: Mapping[Level, int]
) -> None:
    before: Level | None = None
    for level, limit in limits.items():
        assert _found(facts(limit - 1)).get((code, "")) is before
        assert _found(facts(limit)) == {(code, ""): level}
        before = level
    assert _found(facts(0)) == {}


@pytest.mark.parametrize(
    ("free", "total", "level"),
    [
        # 15% and 5% of a large disk.
        (150, 1000, None),
        (149, 1000, WARNING),
        (50, 1000, WARNING),
        (49, 1000, CRITICAL),
        # 10 GB and 3 GB of a small one.
        (10, 40, None),
        (9, 40, WARNING),
        (3, 40, WARNING),
        (2, 40, CRITICAL),
        (0, 40, CRITICAL),
    ],
)
def test_a_disk_speaks_before_it_is_full(free: int, total: int, level: Level | None) -> None:
    facts = replace(GOOD, disks={"files": Disk(free=free * GB, total=total * GB)})
    assert _found(facts) == ({} if level is None else {(C.DISK_FULL, "files"): level})


def test_a_full_disk_is_said_also_when_the_database_is_away_because_of_it() -> None:
    full = replace(GOOD, database=False, disks={"files": Disk(free=0, total=160 * GB)})
    assert set(_found(full)) == {(C.DISK_FULL, "files"), (C.DATABASE_AWAY, "")}


def test_a_few_requests_say_nothing() -> None:
    """One mistake at night is one of one."""
    few = Requests(counted=19, failed=19, counted_long=19, slow=19)
    assert _found(replace(GOOD, requests=few)) == {}


def test_requests_that_fail_are_not_slow_too() -> None:
    both = Requests(counted=100, failed=90, counted_long=100, slow=90)
    assert _found(replace(GOOD, requests=both)) == {(C.API_ERRORS, ""): CRITICAL}
    # Whoever is not there answers nothing, and what was before does not matter.
    assert _found(replace(GOOD, requests=both, api=HOUR)) == {(C.API_SILENT, ""): CRITICAL}


def test_what_cannot_be_reached_speaks_at_once() -> None:
    assert _found(replace(GOOD, redis=False)) == {(C.REDIS_AWAY, ""): CRITICAL}
    assert _found(replace(GOOD, database=False)) == {(C.DATABASE_AWAY, ""): CRITICAL}
    assert _found(replace(GOOD, not_known=("emails",))) == {(C.NOT_KNOWN, "emails"): WARNING}


def test_who_was_never_seen_speaks_too() -> None:
    nobody = replace(GOOD, dispatcher=None, queues=dict.fromkeys(EXPECTED.queues))

    assert _found(nobody) == {
        (C.DISPATCHER_SILENT, ""): CRITICAL,
        **{(C.QUEUE_WITHOUT_WORKER, queue): CRITICAL for queue in EXPECTED.queues},
    }
    assert _found(replace(GOOD, beat=None)) == {(C.BEAT_SILENT, ""): CRITICAL}
    assert _found(replace(GOOD, scanner=None)) == {(C.SCANNER_AWAY, ""): WARNING}


# Everything that a stop can do to the numbers after a day.
LONG = 2 * DAY
BAD = replace(
    GOOD,
    dispatcher=LONG,
    beat=LONG,
    queues=dict.fromkeys(EXPECTED.queues, LONG),
    regular_jobs={name: (LONG, allowed) for name, allowed in EXPECTED.regular_jobs.items()},
    events=Hanging(count=9, oldest=LONG),
    stalled_workflows=Hanging(count=9, oldest=LONG),
    hanging={work: Hanging(count=9, oldest=LONG) for work in Work},
    scanner=LONG,
)


def test_one_problem_gives_one_alert() -> None:
    # The dispatcher works without Redis, and everything else waits for it.
    assert _found(replace(BAD, redis=False, dispatcher=NOW)) == {(C.REDIS_AWAY, ""): CRITICAL}
    # Without a dispatcher the events wait, and nothing else is wrong with them.
    assert _found(replace(GOOD, dispatcher=LONG, events=BAD.events)) == {
        (C.DISPATCHER_SILENT, ""): CRITICAL
    }
    # Beat gives the workers their tasks for a sign of life.
    assert _found(replace(BAD, dispatcher=NOW, events=None)) == {(C.BEAT_SILENT, ""): CRITICAL}
    without_general = replace(BAD, dispatcher=NOW, beat=NOW, events=None, scanner=NOW)
    without_general = replace(without_general, queues={**GOOD.queues, "general": LONG})
    assert _found(without_general) == {(C.QUEUE_WITHOUT_WORKER, "general"): CRITICAL}
    without_scanner = replace(
        GOOD, scanner=LONG, hanging={Work.FILE_CHECKS: Hanging(count=1, oldest=LONG)}
    )
    assert _found(without_scanner) == {(C.SCANNER_AWAY, ""): WARNING}


def test_a_stopped_program_is_noticed_while_the_others_have_problems_too() -> None:
    both = _found(replace(BAD, redis=False))

    assert both == {(C.REDIS_AWAY, ""): CRITICAL, (C.DISPATCHER_SILENT, ""): CRITICAL}


def test_without_a_scanner_nobody_misses_it() -> None:
    off = replace(GOOD, has_scanner=False, scanner=None, signatures_days=30)

    assert alerts(off) == ()


def test_a_server_without_any_backup_speaks_at_once_and_says_why() -> None:
    none = replace(GOOD, backup=None, restore_test=None, backup_problem="the disk is full")
    (found,) = alerts(none)

    assert (found.code, found.level) == (C.BACKUP_OLD, CRITICAL)
    assert "There is no backup. The last try: the disk is full." in found.text
    # A computer for development needs none.
    assert alerts(replace(none, has_backups=False)) == ()


def test_the_backup_is_watched_also_without_redis() -> None:
    old = replace(GOOD, redis=False, backup=7 * HOUR)

    assert _found(old) == {(C.REDIS_AWAY, ""): CRITICAL, (C.BACKUP_OLD, ""): CRITICAL}


# --- Nothing can be forgotten ---------------------------------------------------------------


def test_every_alert_has_a_test_here() -> None:
    assert {one[1] for one in AGES} | {one[1] for one in NUMBERS} | OTHERS == set(AlertCode)
    assert set(WORK_HANGS) == set(Work)


def test_every_alert_has_its_instructions() -> None:
    text = (ROOT / GUIDE).read_text(encoding="utf-8")
    parts = re.split(r"^### `", text, flags=re.MULTILINE)[1:]

    assert [part.split("`")[0] for part in parts] == [code.value for code in AlertCode]
    for part in parts:
        for heading in ("**What it means.**", "**Do first.**", "**It is over when**"):
            assert heading in part, part.splitlines()[0]


def test_every_queue_and_regular_job_is_watched() -> None:
    assert set(EXPECTED.queues) == {queue.value for queue in Queue}
    assert set(EXPECTED.regular_jobs) == {job.name for job in REGULAR_JOBS}
    # The tasks of the events have a queue that is watched.
    assert {job.queue.value for job in EVENT_JOBS.values()} <= set(EXPECTED.queues)
    assert {job.minutes: job.late_after for job in REGULAR_JOBS if job.minutes[0] == "*"} == {
        "*": 5 * MINUTE,
        "*/10": 30 * MINUTE,
    }
    assert all(re.fullmatch(r"\*|\*/\d+|\d+", job.minutes) for job in REGULAR_JOBS)


# --- How it is shown ------------------------------------------------------------------------


def test_the_exit_codes_are_none_of_python() -> None:
    """1 is an error of Python, and 2 a wrong option."""
    assert EXIT_CODES == {Level.OK: 0, WARNING: 3, CRITICAL: 4}


def test_the_state_for_people_and_for_programs() -> None:
    import json

    facts = replace(GOOD, beat=None, events=Hanging(count=2, oldest=90 * MINUTE))
    found = alerts(facts)
    text = as_text(facts, found)
    data: dict[str, Any] = json.loads(as_json(facts, found))

    assert text.startswith("State: critical\n  CRITICAL  beat_silent: Beat was never seen.")
    assert GUIDE in text and "Switched off: emails" in text
    assert "2, the oldest for 90 minutes" in text
    assert "500" in text
    assert data["status"] == "critical"
    # The serious ones first.
    assert [one["code"] for one in data["alerts"]] == ["beat_silent", "events_wait"]
    assert data["facts"]["events"] == {"count": 2, "oldest": 5400}
    assert data["facts"]["beat"] is None


@pytest.mark.parametrize(
    ("age", "words"),
    [
        (None, "never"),
        (5 * NOW, "5 seconds"),
        (5 * MINUTE, "5 minutes"),
        (3 * HOUR, "3 hours"),
        (4 * DAY, "4 days"),
    ],
)
def test_times_in_words(age: timedelta | None, words: str) -> None:
    assert spoken(age) == words


# --- The open health check ------------------------------------------------------------------


def test_strangers_cannot_keep_the_database_busy() -> None:
    now, asked = [0.0], []

    def ask() -> Level:
        asked.append(1)
        return WARNING

    check = BackgroundCheck(ask, clock=lambda: now[0])
    assert {check.level() for _ in range(100)} == {WARNING}
    now[0] = 29
    check.level()
    assert len(asked) == 1
    now[0] = 31
    check.level()
    assert len(asked) == 2


def test_nobody_waits_for_a_slow_answer() -> None:
    now, begun, go_on = [0.0], threading.Event(), threading.Event()

    def ask() -> Level:
        begun.set()
        assert go_on.wait(5)
        return CRITICAL

    check = BackgroundCheck(ask, clock=lambda: now[0])
    thread = threading.Thread(target=check.level)
    thread.start()
    assert begun.wait(5)
    with pytest.raises(ServiceUnavailableError):
        check.level()
    go_on.set()
    thread.join()

    now[0], old = 60, check.level
    begun.clear()
    go_on.clear()
    thread = threading.Thread(target=check.level)
    thread.start()
    assert begun.wait(5)
    assert old() is CRITICAL
    go_on.set()
    thread.join()
