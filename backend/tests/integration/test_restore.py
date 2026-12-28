"""The way back: when it refuses, what it puts right, and how it ends (ADR 0016). The whole round,
with an app that works afterwards, is in ``test_restore_round``."""

import shutil
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import psycopg
import pytest
from alembic import command
from redis import Redis
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker

from app.application.invitations.events import INVITATION, SEND_EVENT, invitation_worker
from app.application.notifications.email_events import EMAIL_EVENT, ask_for_email, email_worker
from app.application.notifications.email_sending import AllowedAddresses
from app.commands.__main__ import run
from app.config import Settings
from app.domain.backups import BackupError, BackupProblem
from app.infrastructure.background_state import look
from app.infrastructure.backup.folder import BackupFolder
from app.infrastructure.backup.settle import NUMBERS_LEFT_OUT, protect_the_audit, settle
from app.infrastructure.checkpointing.factory import setup_checkpointer
from app.infrastructure.database.engine import build_engine, build_session_factory
from app.infrastructure.database.models import NotificationEmail, UserInvitation
from app.infrastructure.database.unit_of_work import SqlUnitOfWork
from app.infrastructure.outbox.dispatcher import OutboxDispatcher
from app.workers.jobs import Services, direct_handlers
from app.workers.watched import expected_work
from app.workers.workflow import LIFECYCLE_EVENTS
from tests.integration.databases import alembic_config, temporary_database
from tests.integration.servers import own_redis, server_settings
from tests.integration.signin import FakeClerk
from tests.integration.test_emails import FakePost
from tests.integration.world import World, build_world

pytestmark = pytest.mark.integration
FILE = "imports/a.csv"


@dataclass
class Saved:
    """One backup, and the database that it is from."""

    folder: Path
    settings: Settings
    world: World


@pytest.fixture(scope="module")
def saved(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Saved]:
    folder = tmp_path_factory.mktemp("saved")
    with temporary_database() as url:
        command.upgrade(alembic_config(url), "head")
        settings = server_settings(url, folder)
        setup_checkpointer(settings)
        engine = build_engine(settings)
        world = build_world(build_session_factory(engine))
        with engine.begin() as connection:
            for statement in (
                "DELETE FROM evidence_items",
                "UPDATE knowledge_doc_versions SET file_deleted_at = now()",
                f"UPDATE import_jobs SET storage_key = '{FILE}', size_bytes = 3, purged_at = NULL,"  # noqa: S608
                " checksum_sha256 ="
                " 'ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad'",
                # Switched off by somebody, long before the backup.
                "ALTER TABLE audit_events DISABLE TRIGGER keep_rows",
            ):
                connection.execute(text(statement))
        engine.dispose()
        path = settings.storage_folder / FILE
        path.parent.mkdir(parents=True)
        path.write_bytes(b"abc")
        assert (
            run(["backup", "new-key", "--to", str(settings.backup_key_file)], settings=settings)
            == 0
        )
        assert run(["backup"], settings=settings) == 0
        yield Saved(folder, settings, world)


@pytest.fixture
def redis_client() -> Iterator["Redis"]:
    with own_redis() as client:
        yield client


@pytest.fixture
def into(saved: Saved, tmp_path: Path, redis_client: "Redis") -> Iterator[Settings]:
    """An empty place: a database, a folder and Redis."""
    with temporary_database() as url:
        settings = server_settings(url, saved.folder)
        yield settings.model_copy(update={"storage_folder": tmp_path / "storage"})


def _tables(settings: Settings) -> int:
    engine = create_engine(settings.database_url.get_secret_value())
    with engine.connect() as connection:
        found = connection.scalar(
            text("SELECT count(*) FROM pg_tables WHERE schemaname IN ('public', 'langgraph')")
        )
    engine.dispose()
    return int(found or 0)


def _refuses(
    settings: Settings, words: str, capsys: pytest.CaptureFixture[str], *more: str
) -> None:
    """And nothing has changed."""
    capsys.readouterr()
    before = _tables(settings)
    assert run(["restore", "newest", *more], settings=settings) == 1
    assert words in capsys.readouterr().err
    assert _tables(settings) == before
    assert not (settings.storage_folder / FILE).exists()


# --- When it refuses ------------------------------------------------------------------------


def test_it_never_writes_over_anything(
    into: Settings, redis_client: "Redis", capsys: pytest.CaptureFixture[str]
) -> None:
    # A database with a table.
    engine = create_engine(into.database_url.get_secret_value(), isolation_level="AUTOCOMMIT")
    with engine.connect() as connection:
        connection.execute(text("CREATE TABLE something (x int)"))
    engine.dispose()
    _refuses(into, "has tables already", capsys)
    with engine.connect() as connection:
        connection.execute(text("DROP TABLE something"))
        # A program that still runs.
        _refuses(into, "Another program uses this database", capsys)
    engine.dispose()

    # A folder with a file that the backup does not know.
    other = into.storage_folder / "evidence" / "x.jpg"
    other.parent.mkdir(parents=True)
    other.write_bytes(b"x")
    _refuses(into, "1 files that are not in this backup", capsys)
    assert other.read_bytes() == b"x"
    other.unlink()

    # Messages for workers, from another moment of the database.
    redis_client.set("a message", "x")
    _refuses(into, "Redis is not empty", capsys)
    assert redis_client.dbsize() == 1
    away = into.model_copy(update={"redis_url": into.redis_url.__class__("redis://localhost:1/0")})
    _refuses(away, "Redis cannot be reached", capsys, "--empty-redis")


def test_it_refuses_a_backup_that_is_not_good(
    saved: Saved, into: Settings, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    copy = tmp_path / "copy"
    assert saved.settings.backup_folder is not None
    shutil.copytree(saved.settings.backup_folder, copy)
    settings = into.model_copy(update={"backup_folder": copy})
    (path,) = copy.glob("*/database.sealed")
    path.write_bytes(path.read_bytes()[:-1])
    _refuses(settings, "end is missing", capsys)

    key = tmp_path / "other.key"
    assert run(["backup", "new-key", "--to", str(key)], settings=settings) == 0
    _refuses(into.model_copy(update={"backup_key_file": key}), "was made with the key", capsys)
    _refuses(into.model_copy(update={"backup_folder": tmp_path}), "no such backup", capsys)


@pytest.mark.parametrize(
    ("change", "words"),
    [
        ({"revision": "9999"}, "this app does not know it"),
        ({"postgres": 160004}, "The backup is from PostgreSQL 16"),
        ({"roles": ("fieldops_nobody",)}, "must be made first: fieldops_nobody"),
    ],
)
def test_it_says_what_does_not_fit(
    into: Settings,
    change: dict[str, Any],
    words: str,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    contents = BackupFolder.contents
    monkeypatch.setattr(
        BackupFolder, "contents", lambda self, one: replace(contents(self, one), **change)
    )
    _refuses(into, words, capsys)


# --- What it does ---------------------------------------------------------------------------


@dataclass
class Back:
    """A database that was just brought back."""

    settings: Settings
    engine: Engine
    factory: sessionmaker[Session]
    world: World

    def sql(self, statement: str, **values: Any) -> list[Any]:
        with self.engine.begin() as connection:
            result = connection.execute(text(statement), values)
            return list(result) if result.returns_rows else []

    def close(self) -> None:
        self.engine.dispose()


@pytest.fixture
def back(saved: Saved, into: Settings) -> Iterator[Back]:
    assert run(["restore", "newest"], settings=into) == 0
    engine = build_engine(into)
    yield Back(into, engine, build_session_factory(engine), saved.world)
    engine.dispose()


def test_the_protection_of_the_audit_is_on_again(back: Back) -> None:
    """It was off when the backup was made, and a plain restore would keep it off."""
    triggers = "SELECT tgname, tgenabled FROM pg_trigger WHERE NOT tgisinternal ORDER BY 1"
    assert back.sql(triggers) == [
        ("keep_rows", "O"),
        ("keep_table", "O"),
    ]
    with psycopg.connect(_plain(back.settings)) as connection:
        protect_the_audit(connection)
        # Its rows are still there.
        assert connection.execute("SELECT count(*) > 0 FROM audit_events").fetchone() == (True,)


@pytest.mark.parametrize("still", ["UPDATE", "DELETE", "TRUNCATE"])
def test_a_protection_that_does_not_work_stops_the_restore(back: Back, still: str) -> None:
    """The triggers are there and on, but do nothing for one kind of change."""
    back.sql(
        "CREATE OR REPLACE FUNCTION keep_audit_events() RETURNS trigger LANGUAGE plpgsql AS $$"
        f" BEGIN IF TG_OP = '{still}' THEN RETURN COALESCE(NEW, OLD); END IF;"
        " RAISE EXCEPTION 'no' USING ERRCODE = 'insufficient_privilege'; END $$"
    )
    with (
        psycopg.connect(_plain(back.settings)) as connection,
        pytest.raises(BackupError, match="not protected"),
    ):
        protect_the_audit(connection)
    assert back.sql("SELECT count(*) > 0 FROM audit_events") == [(True,)]


def test_the_state_says_that_it_is_not_finished(back: Back) -> None:
    facts = look(back.settings, expected_work())
    assert facts.open_restore is not None and facts.open_restore < timedelta(minutes=1)
    # What the old signs said is about another server.
    assert (facts.dispatcher, facts.beat) == (None, None)
    # And the newest backup is as old as the data.
    ((data_until,),) = back.sql("SELECT data_until FROM restores")
    assert back.sql("SELECT seen_at FROM background_signs WHERE name = 'backup'") == [(data_until,)]


def test_numbers_jump_and_the_audit_knows(saved: Saved, back: Back) -> None:
    numbers = "SELECT prefix || organization_id, last_number FROM reference_counters"
    old = create_engine(saved.settings.database_url.get_secret_value())
    with old.connect() as connection:
        before: dict[str, int] = {name: n for name, n in connection.execute(text(numbers))}
    old.dispose()
    assert before
    after = {name: number for name, number in back.sql(numbers)}
    assert after == {name: number + NUMBERS_LEFT_OUT for name, number in before.items()}
    ((changes,),) = back.sql("SELECT changes FROM audit_events WHERE action = 'backup.restored'")
    assert set(changes) == {"backup", "data_until"}


def test_a_restore_that_broke_off_can_be_repeated(
    into: Settings, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def dies(*_: object) -> None:
        raise BackupError(BackupProblem.TOOLS)

    with monkeypatch.context() as patch:
        patch.setattr("app.infrastructure.backup.restore.restore_database", dies)
        assert run(["restore", "newest"], settings=into) == 1
    # The files are there, and the database is still empty.
    assert (into.storage_folder / FILE).read_bytes() == b"abc"
    assert _tables(into) == 0

    assert run(["restore", "newest"], settings=into) == 0
    # And a second time it is not empty any more.
    assert run(["restore", "newest"], settings=into) == 1
    assert "has tables already" in capsys.readouterr().err


def test_when_it_breaks_off_near_its_end_it_says_that_nobody_may_use_it(
    into: Settings, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The rows are there, but emails would go out twice, and the audit may be open."""

    def dies(*_: object, **__: object) -> None:
        raise RuntimeError("made up")

    monkeypatch.setattr("app.infrastructure.backup.restore.settle", dies)
    assert run(["restore", "newest"], settings=into) == 1
    said = capsys.readouterr().err
    assert "Do NOT start the app with this database" in said
    # And the same command does not go on as if nothing had happened.
    assert run(["restore", "newest"], settings=into) == 1
    assert "has tables already" in capsys.readouterr().err


def test_a_database_that_breaks_off_in_the_middle_stays_empty(
    into: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """All or nothing: half a database would look like a good one."""
    whole = BackupFolder.database

    def half(self: Any, one: str) -> Iterator[bytes]:
        content = b"".join(whole(self, one))
        # At its start are the commands for all tables, and in such a small one the rows are only
        # the last part.
        yield content[:-2000]

    # The check before it reads the good one.
    monkeypatch.setattr("app.infrastructure.backup.restore.read_everything", lambda *_, **__: None)
    monkeypatch.setattr(BackupFolder, "database", half)

    assert run(["restore", "newest"], settings=into) == 1
    assert _tables(into) == 0


def test_an_older_backup_gets_the_newest_tables(
    tmp_path: Path, redis_client: "Redis", capsys: pytest.CaptureFixture[str]
) -> None:
    """After a release that went wrong, or when the backup is some versions older."""
    with temporary_database() as url, temporary_database() as new:
        command.upgrade(alembic_config(url), "0037")
        engine = create_engine(url)
        with engine.begin() as connection:
            connection.execute(
                text("INSERT INTO organizations (id, name, status) VALUES (:id, 'A', 'active')"),
                {"id": uuid4()},
            )
        engine.dispose()
        settings = server_settings(url, tmp_path)
        assert (
            run(["backup", "new-key", "--to", str(settings.backup_key_file)], settings=settings)
            == 0
        )
        assert run(["backup"], settings=settings) == 0
        into = server_settings(new, tmp_path)
        assert run(["restore", "newest"], settings=into) == 0
        engine = create_engine(new)
        with engine.connect() as connection:
            assert connection.scalar(text("SELECT count(*) FROM restores")) == 1
            assert connection.scalar(text("SELECT count(*) FROM langgraph.checkpoints")) == 0
        engine.dispose()


# --- What is on its way ---------------------------------------------------------------------


def _event(back: Back, event_type: str, *, sent: timedelta | None, receipt: bool = False) -> UUID:
    """``sent``: so long ago. None: it still waits."""
    event_id, organization_id = uuid4(), back.world.organization_id
    back.sql(
        "INSERT INTO outbox_events (id, organization_id, event_type, schema_version,"
        " aggregate_type, aggregate_id, payload, status, attempt_count, dispatched_at)"
        " VALUES (:id, :organization, :type, 1, 'complaint', :id, '{}', :status, 1, :at)",
        id=event_id,
        organization=organization_id,
        type=event_type,
        status="pending" if sent is None else "dispatched",
        at=None if sent is None else datetime.now(UTC) - sent,
    )
    if receipt:
        back.sql(
            "INSERT INTO event_receipts (id, organization_id, event_id, consumer)"
            " VALUES (gen_random_uuid(), :organization, :id, 'workflow')",
            organization=organization_id,
            id=event_id,
        )
    return event_id


def test_what_a_worker_had_is_sent_again(back: Back) -> None:
    minute = timedelta(minutes=1)
    lost = _event(back, "ComplaintApproved", sent=minute)
    done = _event(back, "ComplaintApproved", sent=minute, receipt=True)
    gave_up = _event(back, "ComplaintApproved", sent=minute)
    back.sql(
        "INSERT INTO task_failures (id, task_name, failure_key, reference, error_class, attempts,"
        " status) VALUES (gen_random_uuid(), 'x', 'x',"
        " jsonb_build_object('event_id', CAST(:id AS text)), 'X', 1, 'open')",
        id=str(gave_up),
    )
    long_ago = _event(back, "ComplaintApproved", sent=timedelta(days=8))
    # Its record is looked for by a job of its own.
    email = _event(back, EMAIL_EVENT, sent=minute)

    settled = settle(
        back.factory,
        backup="another",
        data_until=datetime.now(UTC),
        workflow_events=LIFECYCLE_EVENTS,
    )

    rows = dict(back.sql("SELECT id, status FROM outbox_events"))
    assert {one: rows[one] for one in (lost, done, gave_up, long_ago, email)} == {
        lost: "pending",
        done: "dispatched",
        gave_up: "dispatched",
        long_ago: "dispatched",
        email: "dispatched",
    }
    assert settled.lost_events == 1


def _held(back: Back, what: str) -> tuple[Any, Any]:
    """Something waits to be sent, and a worker gets to it."""
    post, clerk = FakePost(), FakeClerk()
    services = replace(
        Services.build(
            back.settings, session_factory=back.factory, provider=clerk, email_sender=post
        ),
        allowed_addresses=AllowedAddresses(only_to=frozenset(), everybody=True),
    )
    ids, organization_id = back.world.ids, back.world.organization_id
    if what == "email":
        # News that people get by email, and that is still true.
        back.sql("UPDATE notifications SET type = 'complaint_not_accepted'")
        back.sql("UPDATE complaints SET status = 'rejected'")
        back.sql(
            "UPDATE notification_emails SET status = 'pending', sent_at = NULL, reason = NULL,"
            " claimed_by = NULL, claimed_until = NULL, unclear_since = NULL"
        )
        with SqlUnitOfWork(back.factory, email_worker(organization_id)) as uow:
            ask_for_email(uow, ids[NotificationEmail])
            uow.commit()
    else:
        # Somebody who has never signed in. The others need no email.
        back.sql("UPDATE users SET clerk_user_id = NULL")
        back.sql(
            "UPDATE user_invitations SET status = 'pending_send', accepted_at = NULL,"
            " claimed_by = NULL, claimed_until = NULL"
        )
        with SqlUnitOfWork(back.factory, invitation_worker(organization_id)) as uow:
            uow.outbox.add(
                event_type=SEND_EVENT,
                aggregate_type=INVITATION,
                aggregate_id=ids[UserInvitation],
                payload={"invitation_id": str(ids[UserInvitation]), "attempt": 1},
            )
            uow.commit()
    handlers = direct_handlers(services)
    chosen = {name: handlers[name] for name in (EMAIL_EVENT, SEND_EVENT)}
    OutboxDispatcher(back.factory, chosen).run_once()
    return post, clerk


@pytest.mark.parametrize(
    ("what", "table", "event_type"),
    [
        ("email", "notification_emails", EMAIL_EVENT),
        ("invitation", "user_invitations", SEND_EVENT),
    ],
)
def test_nothing_is_sent_before_somebody_has_finished_it(
    back: Back, what: str, table: str, event_type: str, capsys: pytest.CaptureFixture[str]
) -> None:
    post, clerk = _held(back, what)

    assert post.asked == [] and clerk.sent == []
    # It waits for its next look, and does not count as something that hangs.
    waiting = back.sql(
        "SELECT available_at > now() + interval '4 minutes', payload->>'attempt'"
        " FROM outbox_events WHERE status = 'pending' AND event_type = :type",
        type=event_type,
    )
    assert waiting == [(True, "1")]

    # Everything else is done, and somebody finishes it.
    back.sql("UPDATE workflow_runs SET execution_status = 'cancelled', finished_at = now()")
    back.sql(
        "UPDATE outbox_events SET status = 'dispatched', dispatched_at = now() - interval '1 day'"
        " WHERE event_type <> :type",
        type=event_type,
    )
    assert run(["restore", "finish", "--wait", "0"], settings=back.settings) == 0
    assert "1 emails" in capsys.readouterr().out if what == "email" else True
    reason = "reason" if what == "email" else "last_error_class"
    assert back.sql(f"SELECT status, {reason} FROM {table}") == [("failed", "after_restore")]  # noqa: S608
    # From now on, things are sent as always.
    post, clerk = _held(back, what)
    assert (len(post.asked), len(clerk.sent)) == ((1, 0) if what == "email" else (0, 1))


@pytest.mark.parametrize("left", ["event", "with a worker", "workflow"])
def test_it_is_not_finished_while_old_work_waits(
    back: Back, left: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """Otherwise an email that this work makes would go out a second time."""
    back.sql("DELETE FROM outbox_events")
    back.sql("UPDATE workflow_runs SET execution_status = 'cancelled', finished_at = now()")
    change: dict[str, Callable[[], object]] = {
        "event": lambda: _event(back, "ComplaintApproved", sent=None),
        "with a worker": lambda: _event(back, "ComplaintApproved", sent=timedelta(minutes=1)),
        "workflow": lambda: back.sql(
            "UPDATE workflow_runs SET execution_status = 'running', finished_at = NULL,"
            " graph_version = 'lifecycle'"
        ),
    }
    change[left]()

    assert run(["restore", "finish", "--wait", "0"], settings=back.settings) == 1
    assert "Not finished: 1 " in capsys.readouterr().err
    assert back.sql("SELECT released_at FROM restores") == [(None,)]


def test_only_an_open_restore_can_be_finished(
    saved: Saved, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run(["restore", "finish"], settings=saved.settings) == 1
    assert "No restore is open" in capsys.readouterr().err


def _plain(settings: Settings) -> str:
    url = make_url(settings.database_url.get_secret_value()).set(drivername="postgresql")
    return url.render_as_string(hide_password=False)
