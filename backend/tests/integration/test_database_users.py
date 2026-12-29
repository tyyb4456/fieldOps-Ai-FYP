"""The users of the database of a server (ADR 0016, decision 127), made by the very file that a
server uses. PostgreSQL has a container of its own here, because users belong to all databases of a
server, and a computer for development has only one.
"""

import subprocess
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import psycopg
import pytest
from psycopg import sql
from psycopg.errors import InsufficientPrivilege, RaiseException
from pydantic import SecretStr
from sqlalchemy.engine import make_url

from app.commands.__main__ import run
from app.config import BACKEND, Settings
from app.domain.backups import BackupError
from app.domain.retention.rules import Kind
from app.infrastructure.backup.settle import protect_the_audit
from app.infrastructure.database.engine import build_engine, build_session_factory
from app.infrastructure.database.rights import can_switch_off_the_audit
from app.infrastructure.retention.by_age import _moments
from app.workers.jobs import Services
from tests.integration.failures.house import Postgres
from tests.integration.servers import own_redis, server_settings
from tests.integration.world import build_world

pytestmark = pytest.mark.integration
USERS_SQL = BACKEND.parent / "infra" / "server" / "postgres" / "users.sql"
WORDS = {"owner": "the-owner's $1 word", "app": "word-of-app", "backup": "word-of-backup"}


@dataclass
class Users:
    postgres: Postgres
    folder: Path

    def url(self, name: str, database: str = "fieldops") -> str:
        return (
            make_url(self.postgres.url)
            .set(username=f"fieldops_{name}", password=WORDS[name], database=database)
            .render_as_string(hide_password=False)
        )

    def settings(self, name: str, database: str = "fieldops") -> Settings:
        return server_settings(self.url(name, database), self.folder).model_copy(
            update={
                "database_url": SecretStr(self.url(name, database)),
                "pg_tools_container": self.postgres.name,
            }
        )

    def connect(self, name: str, database: str = "fieldops") -> psycopg.Connection:
        """``postgres``: the superuser."""
        url = make_url(self.url(name, database) if name != "postgres" else self.postgres.url)
        return psycopg.connect(
            host=url.host,
            port=url.port,
            user=url.username,
            password=str(url.password),
            dbname=database,
            autocommit=True,
        )

    def sql(
        self, name: str, statement: str, database: str = "fieldops"
    ) -> list[tuple[object, ...]]:
        with self.connect(name, database) as connection:
            done = connection.execute(statement.encode())
            return list(done.fetchall()) if done.description else []

    def make(self) -> str:
        """What the script of a server does. Returns what the log of PostgreSQL got meanwhile."""
        words = "".join(
            f"\\set {name}_password '{word.replace(chr(39), chr(39) * 2)}'\n"
            for name, word in WORDS.items()
        )
        done = subprocess.run(  # noqa: S603
            [
                *("docker", "exec", "-i", self.postgres.name),
                *("psql", "-U", "fieldops", "-d", "postgres", "-q", "-f", "-"),
            ],
            input=words + USERS_SQL.read_text(encoding="utf-8"),
            capture_output=True,
            text=True,
            check=False,
        )
        assert done.returncode == 0, done.stderr
        return done.stderr


@pytest.fixture(scope="module")
def users(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Users]:
    """A new server: the users, the tables, and a row in each of them."""
    postgres = Postgres()
    try:
        postgres.begin()
        users = Users(postgres, tmp_path_factory.mktemp("users"))
        # The image has made one with this name for the superuser.
        users.sql("postgres", "DROP DATABASE fieldops", "postgres")
        users.make()
        assert run(["migrate"], settings=users.settings("owner")) == 0
        engine = build_engine(users.settings("app"))
        # As the app itself: so it may write into every table.
        build_world(build_session_factory(engine))
        engine.dispose()
        users.sql("app", "DELETE FROM evidence_items")
        users.sql("app", "UPDATE import_jobs SET purged_at = now()")
        users.sql("app", "UPDATE knowledge_doc_versions SET file_deleted_at = now()")
        yield users
    finally:
        postgres.end()


def test_making_the_users_again_changes_only_the_passwords(
    users: Users, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(WORDS, "app", "a-new-word")
    before = users.sql("owner", "SELECT count(*) FROM audit_events")
    users.make()
    assert users.sql("app", "SELECT count(*) FROM audit_events") == before
    monkeypatch.undo()
    with pytest.raises(psycopg.OperationalError, match="password"):
        users.connect("app")
    users.make()
    assert users.sql("app", "SELECT 1") == [(1,)]


# --- The app ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "attack",
    [
        "ALTER TABLE audit_events DISABLE TRIGGER USER",
        "ALTER TABLE audit_events DISABLE TRIGGER keep_rows",
        "DROP TRIGGER keep_rows ON audit_events",
        "DROP TABLE audit_events",
        "ALTER TABLE audit_events RENAME TO old_audit",
        "TRUNCATE audit_events",
        "TRUNCATE organizations CASCADE",
        "UPDATE audit_events SET action = 'x'",
        "DELETE FROM audit_events WHERE created_at > now() - interval '35 months'",
        "CREATE OR REPLACE FUNCTION keep_audit_events() RETURNS trigger LANGUAGE plpgsql"
        " AS 'BEGIN RETURN OLD; END'",
        "DROP FUNCTION keep_audit_events() CASCADE",
        "CREATE TRIGGER first BEFORE DELETE ON audit_events FOR EACH ROW"
        " EXECUTE FUNCTION suppress_redundant_updates_trigger()",
        "CREATE RULE nothing AS ON INSERT TO audit_events DO INSTEAD NOTHING",
        "SET session_replication_role = replica",
        "SET ROLE fieldops_owner",
        "SET SESSION AUTHORIZATION fieldops_owner",
        "ALTER ROLE fieldops_app SUPERUSER",
        "GRANT fieldops_owner TO fieldops_app",
        "ALTER TABLE audit_events OWNER TO fieldops_app",
        "ALTER ROLE fieldops_owner PASSWORD 'x'",
        "UPDATE alembic_version SET version_num = '0001'",
        "CREATE TABLE of_my_own (a int)",
        "CREATE SCHEMA of_my_own",
    ],
)
def test_the_app_cannot_touch_the_audit_nor_its_protection(users: Users, attack: str) -> None:
    before = users.sql("owner", "SELECT count(*), max(action) FROM audit_events")
    assert before[0][0]
    with pytest.raises((InsufficientPrivilege, RaiseException)):
        users.sql("app", attack)
    assert users.sql("owner", "SELECT count(*), max(action) FROM audit_events") == before


def test_the_app_cannot_give_itself_a_right(users: Users) -> None:
    """PostgreSQL only warns here, and nothing happens."""
    users.sql("app", "GRANT UPDATE, TRIGGER ON audit_events TO fieldops_app")
    with pytest.raises(InsufficientPrivilege):
        users.sql("app", "UPDATE audit_events SET action = action WHERE false")


def test_each_table_has_rights_and_only_these(users: Users) -> None:
    """A new table that nobody thinks of is a table that the app cannot use after a release."""
    rows = users.sql(
        "postgres",
        "SELECT n.nspname || '.' || c.relname, r.rolname,"
        " array_to_string(ARRAY(SELECT p FROM unnest(ARRAY['SELECT', 'INSERT', 'UPDATE', 'DELETE',"
        " 'TRUNCATE', 'REFERENCES', 'TRIGGER']) p WHERE has_table_privilege(r.oid, c.oid, p)), ' ')"
        " FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace"
        " CROSS JOIN pg_roles r"
        " WHERE c.relkind = 'r' AND n.nspname IN ('public', 'langgraph')"
        " AND r.rolname IN ('fieldops_app', 'fieldops_backup')",
    )
    found = {(str(table), str(role)): str(rights) for table, role, rights in rows}
    assert len(found) > 100
    special = {
        ("public.audit_events", "fieldops_app"): "SELECT INSERT DELETE",
        ("public.alembic_version", "fieldops_app"): "SELECT",
        ("langgraph.checkpoint_migrations", "fieldops_app"): "SELECT",
        ("public.background_signs", "fieldops_backup"): "SELECT INSERT UPDATE DELETE",
    }
    usual = {"fieldops_app": "SELECT INSERT UPDATE DELETE", "fieldops_backup": "SELECT"}
    assert found == {key: special.get(key, usual[key[1]]) for key in found}


def test_the_regular_deletion_has_every_right_that_it_needs(users: Users) -> None:
    """It is the app. A missing right for the audit would only be noticed after 36 months."""
    users.sql(
        "app",
        "INSERT INTO audit_events SELECT (jsonb_populate_record(a, jsonb_build_object("
        "'id', gen_random_uuid(), 'created_at', now() - interval '37 months'))).*"
        " FROM audit_events a LIMIT 1",
    )
    # Otherwise the entry is from before its organization, and stays.
    users.sql("app", "UPDATE organizations SET created_at = now() - interval '40 months'")
    old = "SELECT count(*) FROM audit_events WHERE created_at < now() - interval '36 months'"
    assert users.sql("app", old) == [(1,)]
    services = Services.build(users.settings("app"))
    with services.session_factory() as session:
        at = _moments(session, 24)
    deleted = {kind: services.old_data._step(kind, at) for kind in Kind}
    assert deleted[Kind.AUDIT] == 1
    assert users.sql("app", old) == [(0,)]
    services.session_factory.kw["bind"].dispose()


def test_who_could_switch_it_off_is_noticed(users: Users) -> None:
    for name, could in (("app", False), ("backup", False), ("owner", True)):
        engine = build_engine(users.settings(name))
        with engine.connect() as connection:
            assert can_switch_off_the_audit(connection) is could, name
        engine.dispose()
    engine = build_engine(
        users.settings("app").model_copy(update={"database_url": SecretStr(users.postgres.url)})
    )
    with engine.connect() as connection:
        assert can_switch_off_the_audit(connection)
    engine.dispose()


# --- Migrations, backups and the way back -----------------------------------------------------


def test_only_the_owner_migrates(users: Users, capsys: pytest.CaptureFixture[str]) -> None:
    for name in ("app", "backup"):
        assert run(["migrate"], settings=users.settings(name)) == 1
        assert "must be the one of fieldops_owner" in capsys.readouterr().err
    assert run(["migrate"], settings=users.settings("owner")) == 0


def test_an_old_right_does_not_stay(users: Users) -> None:
    users.sql("owner", "GRANT UPDATE, TRIGGER ON audit_events TO fieldops_app")
    users.sql("app", "UPDATE audit_events SET action = action WHERE false")
    assert run(["migrate"], settings=users.settings("owner")) == 0
    with pytest.raises(InsufficientPrivilege):
        users.sql("app", "UPDATE audit_events SET action = action WHERE false")
    # With this one, the app could put a trigger of its own before ours.
    own = "SELECT has_table_privilege('fieldops_app', 'audit_events', 'TRIGGER')"
    assert users.sql("owner", own) == [(False,)]


def test_a_backup_and_the_way_back_without_a_superuser(
    users: Users, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    saver = users.settings("backup")
    assert run(["backup", "new-key", "--to", str(saver.backup_key_file)], settings=saver) == 0
    assert run(["backup", "--before-release"], settings=saver) == 0
    assert "restored once, as a test" in capsys.readouterr().out
    # The state reads how it went, as another user.
    assert users.sql(
        "app", "SELECT count(*) FROM background_signs WHERE name IN ('backup', 'backup:tried')"
    ) == [(2,)]
    left = "SELECT count(*) FROM pg_database WHERE datname LIKE '%\\_check'"
    assert users.sql("postgres", left) == [(0,)]

    place = {"storage_folder": tmp_path / "storage"}
    with own_redis():
        # A database that somebody has made without the extension.
        users.sql("postgres", "CREATE DATABASE bare OWNER fieldops_owner TEMPLATE template0")
        bare = users.settings("owner", "bare").model_copy(update=place)
        assert run(["restore", "newest", "--empty-redis"], settings=bare) == 1
        assert "must be a copy of fieldops_empty" in capsys.readouterr().err

        make = sql.SQL("CREATE DATABASE new OWNER fieldops_owner TEMPLATE fieldops_empty")
        users.sql("postgres", make.as_string())
        new = users.settings("owner", "new").model_copy(update=place)
        assert run(["restore", "newest", "--empty-redis"], settings=new) == 0
    same = "SELECT count(*) FROM complaints"
    assert users.sql("app", same, "new") == users.sql("app", same)
    with pytest.raises(InsufficientPrivilege):
        users.sql("app", "ALTER TABLE audit_events DISABLE TRIGGER USER", "new")
    with pytest.raises(InsufficientPrivilege):
        users.sql("app", "UPDATE audit_events SET action = 'x'", "new")


def test_the_check_after_a_restore_still_finds_a_trigger_that_is_off(users: Users) -> None:
    with users.connect("owner") as connection:
        connection.autocommit = False
        protect_the_audit(connection)
        connection.execute(
            "CREATE OR REPLACE FUNCTION keep_audit_events() RETURNS trigger LANGUAGE plpgsql"
            " AS 'BEGIN IF TG_OP = ''UPDATE'' THEN RETURN NEW; END IF; RETURN OLD; END'"
        )
        with pytest.raises(BackupError, match="not protected"):
            protect_the_audit(connection)
        connection.rollback()


def test_no_password_is_in_the_log(users: Users) -> None:
    """Also when the file fails in the middle."""
    broken = USERS_SQL.read_text(encoding="utf-8").replace("CREATEROLE NOCREATEDB", "NONSENSE", 1)
    subprocess.run(  # noqa: S603
        [
            *("docker", "exec", "-i", users.postgres.name),
            *("psql", "-U", "fieldops", "-d", "postgres", "-q", "-f", "-"),
        ],
        input="\\set owner_password 'secret-in-a-mistake'\n" + broken,
        capture_output=True,
        text=True,
        check=False,
    )
    time.sleep(0.5)
    log = subprocess.run(  # noqa: S603
        ["docker", "logs", users.postgres.name],  # noqa: S607
        capture_output=True,
        text=True,
        check=True,
    )
    said = log.stdout + log.stderr
    assert "unrecognized role option" in said
    assert "secret-in-a-mistake" not in said
    for word in WORDS.values():
        assert word not in said
