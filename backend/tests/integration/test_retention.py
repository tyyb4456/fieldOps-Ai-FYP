"""What is old goes, and nothing else (ADR 0016, Doc 11 §17.2)."""

# ruff: noqa: S608 - only names of our own tables

import os
import threading
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import event

from app.application.evidence.cleanup import DiscardUnusedFiles
from app.commands.__main__ import run
from app.domain.retention.data import TABLES, Holds, Rule
from app.domain.retention.rules import Kind, Stop
from app.infrastructure.database.base import Base
from app.infrastructure.database.one_at_a_time import TAKE, SomebodyElseError, alone
from app.infrastructure.database.unit_of_work import unit_of_work_factory
from app.infrastructure.repositories.evidence import SqlEvidenceDirectory
from app.infrastructure.retention.by_age import NotSwitchedError
from app.infrastructure.storage.inventory import expected_files
from devtools.much_data import fill
from tests.integration.old_data import OldData, copy_of, made
from tests.integration.world import World

pytestmark = pytest.mark.integration

# By kind: how a row becomes so old, how old it may be, and which tables change when it goes.
AGES: dict[Kind, tuple[str, str, set[str]]] = {
    Kind.EVENTS: (
        "UPDATE outbox_events SET dispatched_at = {at}",
        "30 days",
        {"outbox_events", "event_receipts"},
    ),
    Kind.REPEATS: (
        "UPDATE idempotency_records SET created_at = {at}",
        "30 days",
        {"idempotency_records"},
    ),
    Kind.FAILURES: (
        "INSERT INTO task_failures (id, task_name, failure_key, reference, error_class, attempts,"
        " status, resolved_at)"
        " VALUES (gen_random_uuid(), 't', 'k', '{{}}', 'E', 1, 'resolved', {at})",
        "30 days",
        {"task_failures"},
    ),
    Kind.REASONS: (
        "UPDATE audit_reasons SET created_at = {at}",
        "24 months",
        {"audit_reasons"},
    ),
    Kind.LEAVE: (
        "UPDATE technician_time_off SET ends_at = {at}, starts_at = {at} - interval '1 day'",
        "12 months",
        {"technician_time_off"},
    ),
    Kind.AUDIT: ("UPDATE audit_events SET created_at = {at}", "36 months", {"audit_events"}),
    Kind.CHATS: (
        "UPDATE conversations SET linked_complaint_id = NULL, linked_work_order_id = NULL,"
        " scope = 'general', last_activity_at = {at}",
        "24 months",
        {
            "conversations",
            "messages",
            "agent_runs",
            "agent_run_events",
            "tool_executions",
            "prepared_actions",
            "complaints",
        },
    ),
}


@pytest.fixture(scope="module")
def template() -> Iterator[tuple[str, World]]:
    with made() as one:
        yield one


@pytest.fixture
def old(template: tuple[str, World], tmp_path: Path) -> Iterator[OldData]:
    with copy_of(template, tmp_path / "storage") as one:
        yield one


def _end(old: OldData, ago: str) -> None:
    old.sql(f"UPDATE complaints SET status_changed_at = now() - interval '{ago}'")


# --- How long -----------------------------------------------------------------------------


@pytest.mark.parametrize("kind", AGES)
def test_just_below_the_limit_it_stays_and_above_it_it_goes(old: OldData, kind: Kind) -> None:
    aged, limit, tables = AGES[kind]
    old.sql(aged.format(at=f"now() - interval '{limit}' + interval '1 hour'"))
    old.on()
    before = old.everything()
    assert old.due() == {}
    old.by_age.run()
    assert old.changed_by(before) == set()

    old.sql(aged.format(at=f"now() - interval '{limit}' - interval '1 hour'"))
    before = old.everything()
    due = old.due()
    assert set(due) == {kind}
    assert old.by_age.run()[kind] == due[kind]
    # Nothing else goes with it.
    assert old.changed_by(before) == tables
    assert old.due() == {}


def test_every_kind_is_tested() -> None:
    assert set(AGES) | {Kind.FILES, Kind.COMPLAINTS} == set(Kind)


def test_the_words_and_files_of_a_complaint(old: OldData) -> None:
    old.sql("UPDATE conversations SET last_activity_at = now() - interval '31 days'")
    _end(old, "24 months' + interval '1 hour")
    old.on()
    before, files = old.everything(), old.files()
    old.by_age.run()
    assert (old.changed_by(before), old.files()) == (set(), files)
    assert len(files) == 2

    _end(old, "24 months' - interval '1 hour")
    assert old.due() == {Kind.CHATS: 1, Kind.COMPLAINTS: 1}
    done = old.by_age.run()

    assert (done[Kind.CHATS], done[Kind.COMPLAINTS]) == (1, 1)
    assert old.files() == set()
    assert old.one("SELECT count(*) FROM evidence_items") == 0
    assert old.one("SELECT content_deleted_at IS NOT NULL FROM complaints") is True
    # The complaint is still there, with its number, its dates and who did what.
    for table in ("complaints", "work_orders", "approval_decisions", "complaint_status_history"):
        assert old.one(f"SELECT count(*) FROM {table}") == len(before[table]), table
    assert old.one(
        "SELECT changes FROM audit_events WHERE action = 'complaint.content_deleted'"
    ) == {"files": 1}
    # And only once.
    assert old.due() == {}


_MARK = "Typed by somebody"
_OF_COMPLAINTS = (Rule.COMPLAINT, Rule.COMPLAINT_ROW, Rule.FILE, Rule.CHAT, Rule.REPORT)


def _mark_all_words(old: OldData) -> set[str]:
    """Writes into every column of the list that holds words."""
    marked = set()
    old.sql("UPDATE work_order_updates SET update_type = 'measurement', value = 1, unit = 'bar'")
    for name, table in TABLES.items():
        for column, holds in table.columns.items():
            if holds is not Holds.WORDS:
                continue
            is_json = "JSON" in str(Base.metadata.tables[name].columns[column].type)
            value = f'{{"x": "{_MARK}"}}' if is_json else _MARK
            old.sql(f'UPDATE "{name}" SET {column} = :value', value=value)
            if old.one(f'SELECT count(*) FROM "{name}"'):
                marked.add(f"{name}.{column}")
    return marked


def _places_of(old: OldData, mark: str) -> set[str]:
    return {
        f"{name}.{column.name}"
        for name, table in Base.metadata.tables.items()
        for column in table.columns
        if old.one(
            f'SELECT count(*) FROM "{name}" WHERE "{column.name}"::text ILIKE :mark',
            mark=f"%{mark}%",
        )
    }


def test_no_word_of_a_complaint_is_forgotten(old: OldData) -> None:
    """A new column with words that nobody empties is found here."""
    old.sql("UPDATE conversations SET last_activity_at = now() - interval '31 days'")
    # The entry of the world is about this complaint.
    old.sql("UPDATE audit_reasons SET id = (SELECT id FROM audit_events LIMIT 1)")
    marked = _mark_all_words(old)
    assert _places_of(old, _MARK) == marked
    _end(old, "25 months")
    old.on()

    old.by_age.run()

    of_complaints = {name for name, table in TABLES.items() if table.rule in _OF_COMPLAINTS}
    left = {place for place in _places_of(old, _MARK) if place.split(".")[0] in of_complaints}
    # On purpose: it is the history of the equipment (ADR 0016).
    assert left == {"completion_reports.content"}
    assert "audit_reasons.text" not in _places_of(old, _MARK)


def test_a_chat_in_which_somebody_has_just_written_stays(old: OldData) -> None:
    _end(old, "10 years")
    old.sql("UPDATE conversations SET last_activity_at = now() - interval '29 days'")
    assert Kind.CHATS not in old.due()
    old.sql("UPDATE conversations SET last_activity_at = now() - interval '31 days'")
    assert old.due()[Kind.CHATS] == 1
    old.sql("UPDATE agent_runs SET status = 'running', finished_at = NULL")
    assert Kind.CHATS not in old.due()


def test_a_chat_about_a_job_counts_from_the_end_of_its_complaint(old: OldData) -> None:
    old.sql(
        "UPDATE conversations SET scope = 'work_order', linked_complaint_id = NULL,"
        " linked_work_order_id = (SELECT id FROM work_orders LIMIT 1),"
        " last_activity_at = now() - interval '20 years' + interval '1 day'"
    )
    assert Kind.CHATS not in old.due()
    _end(old, "25 months")
    assert old.due()[Kind.CHATS] == 1


# --- What somebody still needs ------------------------------------------------------------


def _another_complaint(old: OldData, *, status: str, relation: str, to: Any) -> Any:
    new = uuid4()
    old.sql(
        "INSERT INTO complaints (id, organization_id, reference, customer_account_id,"
        " created_by_user_id, description, status, version, priority, reopen_count,"
        " related_complaint_id, relation_kind, cancelled_at, cancel_reason_code)"
        " SELECT :id, organization_id, 'FO-99', customer_account_id, created_by_user_id, 'Again.',"
        " :status, 1, 'normal', 0, :to, :relation, now(), 'duplicate' FROM complaints LIMIT 1",
        id=new,
        status=status,
        to=to,
        relation=relation,
    )
    return new


def test_an_open_complaint_is_never_touched(old: OldData) -> None:
    _end(old, "19 years")
    for status in ("pending_admin_review", "in_progress", "awaiting_customer_confirmation"):
        old.sql("UPDATE complaints SET status = :status", status=status)
        assert Kind.COMPLAINTS not in old.due()
    for status in ("completed", "cancelled", "rejected"):
        old.sql("UPDATE complaints SET status = :status", status=status)
        assert old.due()[Kind.COMPLAINTS] == 1


def test_it_stays_while_an_open_one_belongs_to_it(old: OldData) -> None:
    _end(old, "25 months")
    first = old.one("SELECT id FROM complaints")
    follow_up = _another_complaint(old, status="assigned", relation="follow_up", to=first)
    assert Kind.COMPLAINTS not in old.due()
    old.sql("UPDATE complaints SET status = 'rejected' WHERE id = :id", id=follow_up)
    assert old.due()[Kind.COMPLAINTS] == 1
    # The other way round: an old duplicate of one that is still open.
    old.sql("UPDATE complaints SET status = 'in_progress' WHERE id = :id", id=first)
    old.sql(
        "UPDATE complaints SET status = 'cancelled', relation_kind = 'duplicate_of',"
        " status_changed_at = now() - interval '25 months' WHERE id = :id",
        id=follow_up,
    )
    assert Kind.COMPLAINTS not in old.due()


def test_after_a_rejected_reopening_it_counts_from_the_new_end(old: OldData) -> None:
    old.sql("UPDATE complaints SET completed_at = now() - interval '30 months'")
    assert Kind.COMPLAINTS not in old.due()


def test_it_stays_while_it_can_be_reopened(old: OldData) -> None:
    _end(old, "25 months")
    old.sql("UPDATE complaints SET completed_at = status_changed_at")
    old.sql("""UPDATE organizations SET settings = '{"reopen_window_days"\\: 900}'""")
    assert Kind.COMPLAINTS not in old.due()
    # Nobody can reopen this one.
    old.sql("UPDATE complaints SET closed_by = 'admin'")
    assert old.due()[Kind.COMPLAINTS] == 1


def test_somebody_is_faster_than_the_deletion(
    old: OldData, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A follow-up is reported after the list was read. The complaint is asked again."""
    _end(old, "25 months")
    old.on()
    first = old.one("SELECT id FROM complaints")
    normal = type(old.by_age)._one_complaint

    def slow(self: Any, complaint_id: Any, at: Any) -> int:
        if complaint_id == first and old.one("SELECT count(*) FROM complaints") == 1:
            _another_complaint(old, status="assigned", relation="follow_up", to=first)
        return normal(self, complaint_id, at)

    monkeypatch.setattr(type(old.by_age), "_one_complaint", slow)
    assert old.by_age.run()[Kind.COMPLAINTS] == 0
    assert old.one("SELECT description FROM complaints WHERE id = :id", id=first) == "It drips."


def test_somebody_writes_in_a_chat_before_it_goes(
    old: OldData, monkeypatch: pytest.MonkeyPatch
) -> None:
    _end(old, "25 months")
    old.sql("UPDATE conversations SET last_activity_at = now() - interval '40 days'")
    old.on()
    normal = type(old.by_age)._still_due

    def slow(session: Any, at: Any, chats: Any) -> Any:
        old.sql("UPDATE conversations SET last_activity_at = now()")
        return normal(session, at, chats)

    monkeypatch.setattr(type(old.by_age), "_still_due", staticmethod(slow))
    assert old.by_age.run()[Kind.CHATS] == 0
    assert old.one("SELECT count(*) FROM conversations") == 1


def test_a_workflow_that_waits_keeps_its_records(old: OldData) -> None:
    """Without them its last step would be done a second time."""
    run_id = old.one("SELECT id FROM workflow_runs")
    old.sql(
        "UPDATE idempotency_records SET actor_type = 'workflow', actor_id = NULL,"
        f" key = 'wf-{run_id}-details-1', created_at = now() - interval '90 days'"
    )
    assert old.due() == {Kind.REPEATS: 1}
    for status in ("waiting_for_external_input", "waiting_for_human", "running", "failed"):
        old.sql("UPDATE workflow_runs SET execution_status = :status", status=status)
        assert old.due() == {}, status


def test_what_was_saved_from_a_chat_is_known_as_long_as_the_chat(old: OldData) -> None:
    old.sql(
        f"UPDATE idempotency_records SET key = 'chat:{uuid4()}:x',"
        " created_at = now() - interval '90 days'"
    )
    assert old.due() == {}


def test_an_event_that_got_lost_stays_while_its_complaint_is_open(old: OldData) -> None:
    complaint_id = old.one("SELECT id FROM complaints")
    old.sql("DELETE FROM event_receipts")
    old.sql(
        "UPDATE outbox_events SET event_type = 'ComplaintApproved',"
        " dispatched_at = now() - interval '90 days',"
        f""" payload = '{{"complaint_id"\\: "{complaint_id}"}}'"""
    )
    assert old.due() == {Kind.EVENTS: 1}
    old.sql("UPDATE complaints SET status = 'approved'")
    assert old.due() == {}


def test_an_event_stays_while_a_person_has_to_look_at_it(old: OldData) -> None:
    event_id = old.one("SELECT id FROM outbox_events")
    old.sql(
        "UPDATE outbox_events SET status = 'failed', dispatched_at = NULL,"
        " created_at = now() - interval '90 days'"
    )
    assert old.due() == {Kind.EVENTS: 1}
    old.sql(
        "INSERT INTO task_failures (id, task_name, failure_key, reference, error_class, attempts,"
        " status) VALUES (gen_random_uuid(), 'outbox.dispatch', 'k',"
        f""" '{{"event_id"\\: "{event_id}"}}', 'E', 1, 'open')"""
    )
    assert old.due() == {}
    old.sql("UPDATE outbox_events SET status = 'pending'")
    old.sql("DELETE FROM task_failures")
    assert old.due() == {}


def test_a_row_from_before_its_organization_has_a_wrong_date(old: OldData) -> None:
    """A computer without a clock starts in 1970."""
    _end(old, "21 years")
    old.sql("UPDATE conversations SET last_activity_at = '1970-01-01'")
    old.sql("UPDATE audit_events SET created_at = '1970-01-01'")
    assert old.due() == {}


# --- Files --------------------------------------------------------------------------------


def _key(folder: str = "evidence") -> str:
    return f"{folder}/{uuid4()}/{uuid4()}.jpg"


def test_files_of_nobody_go_after_a_week(old: OldData) -> None:
    young, nobodys = _key(), {_key("evidence"), _key("imports"), _key("knowledge")}
    old.save(young, days_old=6.9)
    for key in nobodys:
        old.save(key, days_old=7.1)
    strange = old.folder / "notes" / "read-me.jpg"
    strange.parent.mkdir()
    strange.write_bytes(b"somebody has put it here")
    half = old.folder / "evidence" / "0123.part"
    writing = old.folder / "evidence" / "4567.part"
    for path, days in ((strange, 90), (half, 1.1), (writing, 0.9)):
        path.write_bytes(b"half")
        _age(path, days)
    known = old.files() - nobodys - {"evidence/0123.part"}
    # Also those that somebody still needs are old.
    for key in known - {young, "evidence/4567.part"}:
        _age(old.folder / key, 90)
    assert old.due() == {Kind.FILES: 4}
    old.on()

    assert old.by_age.run()[Kind.FILES] == 4
    assert old.files() == known
    assert {young, "notes/read-me.jpg", "evidence/4567.part"} < known


def test_a_file_whose_row_comes_in_this_moment_stays(
    old: OldData, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The folder is read first, and then the database. Each time that it looks, another file comes
    at just that moment."""
    old.on()
    normal, came = expected_files, list[str]()

    def slow(connection: Any) -> Any:
        came.append(late := _key())
        old.save(late, days_old=30)
        old.sql(
            "INSERT INTO evidence_items (id, organization_id, complaint_id, status,"
            " submitted_by_user_id, evidence_type, storage_key, content_type, size_bytes,"
            " checksum_sha256, original_file_name, submitted_role)"
            " SELECT gen_random_uuid(), organization_id, id, 'pending', created_by_user_id,"
            " 'document', :key, 'application/pdf', 7, repeat('0', 64), 'a.pdf', 'customer'"
            " FROM complaints LIMIT 1",
            key=late,
        )
        # What was there before is what this transaction sees.
        return {key: file for key, file in normal(connection).items() if key != late}

    monkeypatch.setattr("app.infrastructure.retention.orphans.expected_files", slow)
    old.save(_key(), days_old=30)
    assert old.by_age.run()[Kind.FILES] == 1
    assert len(came) > 1
    assert set(came) <= old.files()


def _age(path: Path, days: float) -> None:
    at = time.time() - days * 24 * 3600
    os.utime(path, (at, at))


@pytest.mark.parametrize("belongs", [True, False])
def test_a_folder_of_another_database_stays_as_it_is(old: OldData, belongs: bool) -> None:
    """Then no row knows its files."""
    old.on()
    if not belongs:
        old.sql("DELETE FROM evidence_items")
    for _ in range(6 if belongs else 1):
        old.save(_key(), days_old=30)
    files = old.files()

    assert old.by_age.run()[Kind.FILES] == 0
    assert old.files() == files
    look = old.by_age.show()
    assert look.stopped == (Kind.FILES,)
    # Somebody has looked, and it is right.
    old.by_age.approve(total=look.total)
    old.by_age.run()
    # These two are new, and nobody knows whether their row still comes.
    assert len(old.files()) == 2


# --- Only showing, and the switch ---------------------------------------------------------


def test_at_first_it_only_counts(old: OldData, capsys: pytest.CaptureFixture[str]) -> None:
    for aged, _, _ in AGES.values():
        old.sql(aged.format(at="now() - interval '19 years'"))
    _end(old, "25 months")
    old.save(_key(), days_old=30)
    before, files = old.everything(), old.files()

    assert run(["retention", "show"], settings=old.settings) == 0
    # Nothing at all, also not in its own tables.
    assert (old.everything(), old.files()) == (before, files)
    shown = capsys.readouterr().out
    assert "switched OFF" in shown
    for _ in range(3):
        assert not any(old.by_age.run().values())
    assert (old.changed_by(before), old.files()) == (set(), files)
    assert old.one("SELECT count(*) FROM retention_days") == len(Kind)
    look = old.by_age.show()
    assert set(look.due) == set(Kind) and all(look.due.values())
    assert f"--total {look.total}" in shown


def test_what_is_shown_is_what_goes(tmp_path: Path, template: tuple[str, World]) -> None:
    """With the data of 1500 complaints of all ages."""
    with copy_of(template, tmp_path / "storage") as old:
        fill(old.url, complaints=1500)
        # Otherwise no entry of the made-up ones is old enough.
        old.sql("UPDATE audit_events SET created_at = created_at - interval '6 months'")
        old.save(_key(), days_old=30)
        shown = old.by_age.show().due
        for kind in (Kind.EVENTS, Kind.REPEATS, Kind.AUDIT, Kind.CHATS, Kind.COMPLAINTS):
            assert shown[kind] >= 20, kind
        old.on()
        assert old.by_age.run() == shown
        assert old.due() == {}


def test_nobody_switches_it_on_by_mistake(old: OldData, capsys: pytest.CaptureFixture[str]) -> None:
    _end(old, "25 months")
    total = old.by_age.show().total
    with pytest.raises(SystemExit):
        run(["retention", "on"], settings=old.settings)
    assert run(["retention", "on", "--total", str(total + 11)], settings=old.settings) == 1
    assert f"The total is {total} now" in capsys.readouterr().err
    assert not old.by_age.show().is_on

    assert run(["retention", "on", "--total", str(total)], settings=old.settings) == 0
    assert old.by_age.show().is_on
    assert run(["retention", "on", "--total", str(total)], settings=old.settings) == 1
    assert run(["retention", "off"], settings=old.settings) == 0
    before = old.everything()
    old.by_age.run()
    assert old.changed_by(before) == set()
    assert run(["retention", "off"], settings=old.settings) == 1
    assert run(["retention", "approve", "--total", "0"], settings=old.settings) == 1
    actions = old.sql("SELECT action FROM audit_events WHERE action LIKE 'retention.%' ORDER BY 1")
    assert actions == [("retention.switched_off",), ("retention.switched_on",)]


# --- What stops it ------------------------------------------------------------------------


def _is_stopped(old: OldData, why: Stop) -> None:
    before = old.everything()
    assert not any(old.by_age.run().values())
    assert old.changed_by(before) == set()
    look = old.by_age.show()
    assert why is (Stop.MUCH_MORE if look.stopped else look.stop)


def test_a_clock_that_jumps_by_a_year_deletes_nothing(old: OldData) -> None:
    """For the app it is the same whether the clock jumps or nothing has run for a year."""
    _end(old, "25 months")
    old.on()
    old.sql("UPDATE retention_switch SET looked_at = now() - interval '1 year'")
    _is_stopped(old, Stop.LONG_SILENCE)
    assert old.one("SELECT stopped FROM retention_switch") == "long_silence"
    # It does not go away by itself, or it would delete everything an hour later.
    _is_stopped(old, Stop.LONG_SILENCE)
    # The clock was ahead, and is right again.
    old.sql("UPDATE retention_switch SET looked_at = now() + interval '1 year'")
    _is_stopped(old, Stop.LONG_SILENCE)

    old.by_age.approve(total=old.by_age.show().total)
    assert old.by_age.run()[Kind.COMPLAINTS] == 1
    assert old.one("SELECT stopped FROM retention_switch") is None


def test_a_weekend_without_the_server_is_no_problem(old: OldData) -> None:
    _end(old, "25 months")
    old.on()
    old.sql("UPDATE retention_switch SET looked_at = now() - interval '47 hours'")
    assert old.by_age.run()[Kind.COMPLAINTS] == 1


@pytest.mark.parametrize("hours", [-1, 1])
def test_two_clocks_that_differ_delete_nothing(old: OldData, hours: int) -> None:
    _end(old, "25 months")
    old.on()
    old.by_age.clock = lambda: datetime.now(UTC) + timedelta(hours=hours)
    _is_stopped(old, Stop.CLOCKS_DIFFER)
    old.by_age.clock = lambda: datetime.now(UTC)
    assert old.by_age.run()[Kind.COMPLAINTS] == 1


def _many_reasons(old: OldData, count: int) -> None:
    old.sql(
        "INSERT INTO audit_reasons (id, organization_id, text, created_at)"
        " SELECT gen_random_uuid(), (SELECT id FROM organizations), 'x', now() - interval '3 years'"
        " FROM generate_series(1, :count)",
        count=count,
    )


def test_a_number_that_is_suddenly_much_larger_deletes_nothing(old: OldData) -> None:
    old.on()
    _many_reasons(old, 500)
    assert old.by_age.run()[Kind.REASONS] == 500
    _many_reasons(old, 5001)
    _end(old, "25 months")
    done = old.by_age.run()
    # The others go on.
    assert (done[Kind.REASONS], done[Kind.COMPLAINTS]) == (0, 1)
    assert old.by_age.show().stopped == (Kind.REASONS,)
    assert old.by_age.run()[Kind.REASONS] == 0
    # Also when some more come later.
    _many_reasons(old, 1)
    assert old.by_age.run()[Kind.REASONS] == 0

    total = old.by_age.show().total
    with pytest.raises(NotSwitchedError):
        old.by_age.approve(total=total - 60)
    old.by_age.approve(total=total)
    assert old.by_age.run()[Kind.REASONS] == 5002


def test_the_number_of_another_day_counts_too(old: OldData) -> None:
    old.on()
    old.by_age.run()
    old.sql(
        "INSERT INTO retention_days (kind, day, due) VALUES"
        " ('typed_reasons', (now() at time zone 'UTC')::date - 13, 600)"
    )
    _many_reasons(old, 5900)
    assert old.by_age.run()[Kind.REASONS] == 5900
    old.sql("UPDATE retention_days SET day = day - 1 WHERE due = 600")
    old.sql("DELETE FROM retention_days WHERE due = 5900")
    _many_reasons(old, 5900)
    assert old.by_age.run()[Kind.REASONS] == 0


# --- Together with others -----------------------------------------------------------------


def test_never_together_with_a_backup_a_migration_or_another_one(old: OldData) -> None:
    _end(old, "25 months")
    old.on()
    before = old.everything()
    with alone(old.engine):
        assert old.by_age.run() == {}
        with pytest.raises(SomebodyElseError), alone(old.engine):
            pass
    assert old.changed_by(before) == set()
    # The lock does not stay with a connection of the pool.
    assert old.by_age.run()[Kind.COMPLAINTS] == 1
    with alone(old.engine):
        pass


def test_the_next_one_can_come_directly_afterwards(old: OldData) -> None:
    """PostgreSQL ends a connection a moment after it was closed. The next regular job found the
    lock still taken, in one of 70 times, and did nothing for an hour."""
    is_free: list[Any] = []

    def before_it_closes(*_: Any) -> None:
        is_free.append(old.sql(TAKE)[0][0])
        old.sql("SELECT pg_advisory_unlock_all()")

    event.listen(old.engine, "close_detached", before_it_closes)
    with alone(old.engine):
        pass
    assert is_free == [True]


def test_a_lock_whose_connection_is_gone_is_no_error(old: OldData) -> None:
    with alone(old.engine):
        old.sql(
            "SELECT pg_terminate_backend(pid) FROM pg_locks WHERE locktype = 'advisory'"
            " AND database = (SELECT oid FROM pg_database WHERE datname = current_database())"
        )
    with alone(old.engine):
        pass


def test_two_at_the_same_time_delete_once(old: OldData) -> None:
    _end(old, "25 months")
    old.on()
    done: list[Any] = []
    threads = [threading.Thread(target=lambda: done.append(old.by_age.run())) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sum(one.get(Kind.COMPLAINTS, 0) for one in done) == 1
    entries = "SELECT count(*) FROM audit_events WHERE action = 'complaint.content_deleted'"
    assert old.one(entries) == 1


def test_who_works_on_a_row_is_not_held_up(old: OldData) -> None:
    """And keeps it until the next run."""
    _end(old, "25 months")
    old.on()
    with old.factory.begin() as session:
        session.execute(Base.metadata.tables["complaints"].select().with_for_update())
        assert old.by_age.run()[Kind.COMPLAINTS] == 0
    assert old.by_age.run()[Kind.COMPLAINTS] == 1


# --- Breaking off -------------------------------------------------------------------------


class _BrokenOffError(Exception):
    pass


def test_it_can_break_off_at_every_step(template: tuple[str, World], tmp_path: Path) -> None:
    """At each statement of the deletion once. The next runs finish it, whatever is left."""
    steps, end = _break_off(template, tmp_path / "0", at=0)
    assert steps > 40

    with ThreadPoolExecutor(4) as together:
        tried = together.map(
            lambda at: _break_off(template, tmp_path / str(at), at=at), range(1, steps + 1)
        )
    assert {str(left) for _, left in tried} == {str(end)}


def _break_off(template: tuple[str, World], folder: Path, *, at: int) -> tuple[int, dict[str, Any]]:
    """How many statements a run has, and what is there in the end. 0: it does not break off."""
    count = 0

    def breaks(*_: Any) -> None:
        nonlocal count
        count += 1
        if count == at:
            raise _BrokenOffError

    with copy_of(template, folder) as old:
        _end(old, "25 months")
        old.sql("UPDATE conversations SET last_activity_at = now() - interval '40 days'")
        old.on()
        event.listen(old.engine, "before_cursor_execute", breaks)
        try:
            old.by_age.run()
            assert not at
        except _BrokenOffError:
            assert at
        finally:
            event.remove(old.engine, "before_cursor_execute", breaks)
        _no_file_without_a_row(old)
        old.by_age.run()
        DiscardUnusedFiles(
            SqlEvidenceDirectory(old.factory), unit_of_work_factory(old.factory), old.storage
        ).execute()
        assert old.files() == set(), at
        assert old.one("SELECT description FROM complaints") == ""
        counts = " UNION ALL ".join(f"SELECT '{name}', count(*) FROM {name}" for name in TABLES)
        return count, dict(old.sql(f"{counts} ORDER BY 1"))


def _no_file_without_a_row(old: OldData) -> None:
    keys = {key for (key,) in old.sql("SELECT storage_key FROM evidence_items")}
    assert {file.replace("-preview", "") for file in old.files()} <= keys
