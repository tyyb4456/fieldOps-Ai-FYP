"""A new version of the app, and the way back (ADR 0016, Phase 12, Part I), with the real script.

    uv run pytest -m server tests/server/test_release.py        as root and alone, about 25 minutes

v1.0.0 is the version that was really there before this work, and v1.1.0 is this one. So a pull
request that breaks the way back for its predecessor fails here, or says itself that there is none.
The others are made up. The tests run in this order, on one server.
"""

import os
import re
import signal
import subprocess
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx2
import pytest

from tests.integration.failures.way import ADMIN, Way
from tests.server.conftest import looked_after
from tests.server.package import Package
from tests.server.people import People, nothing_is_lost_and_nothing_twice
from tests.server.versions import MIGRATIONS, Versions, git

pytestmark = pytest.mark.server
OURS = ("api-1", "api-2", "dispatcher", "beat", "general", "workflow", "ingestion", "backup")
OTHERS = ("postgres", "redis", "clamav", "proxy")
# A step that is good, and that the version before works with.
GOOD = "CREATE TABLE made_up (id int PRIMARY KEY)"


@pytest.fixture(scope="module")
def versions(tmp_path_factory: pytest.TempPathFactory) -> Versions:
    return Versions.build(tmp_path_factory.mktemp("versions"))


@pytest.fixture(scope="module")
def server(tmp_path_factory: pytest.TempPathFactory, versions: Versions) -> Iterator[Package]:
    """Installed with the version before, from a clone of its own."""
    folder = Path(tmp_path_factory.mktemp("release", numbered=True))
    git(folder, "clone", "--quiet", str(versions.origin), "app")
    git(folder / "app", "checkout", "--quiet", "--detach", "v1.0.0")
    package = Package(
        folder,
        name="fieldops-release",
        program=folder / "app" / "infra" / "server" / "fieldops",
        version=None,
    )
    package.end()
    package.forget_versions()
    package.before_the_first_start()
    for one in looked_after(package):
        one.script("install")
        one.move_in()
        yield one


# --- Looking at it ----------------------------------------------------------------------------


def _clone(server: Package) -> Path:
    return server.program.parents[2]


def _runs(server: Package) -> str:
    """The version of all programs, of the folder, and of the note. They must be the same."""
    images = {server.inspect(one)["Config"]["Image"].split(":")[1] for one in OURS}
    head = git(_clone(server), "rev-parse", "HEAD")
    note = (server.home / "version").read_text().strip()
    assert git(_clone(server), "rev-parse", f"{note}^{{commit}}") == head
    assert images == {note}
    assert not (server.home / "release-is-open").exists()
    return note


def _ids(server: Package) -> dict[str, str]:
    return {program: server.inspect(program)["Id"] for program in (*OURS, *OTHERS)}


def _database(server: Package) -> str:
    return str(server.sql("SELECT version_num FROM alembic_version")[0][0])


def _backups(server: Package) -> list[list[str]]:
    """The newest first: its ID, "until", day, time, "UTC", kind, and more."""
    lines = [line.split() for line in server.script("backup", "list").splitlines()]
    return [line for line in lines if line and re.match(r"\d{8}T", line[0])]


def _release(server: Package, version: str, *words: str, given: str = "") -> tuple[int, str]:
    if "\nrelease()" in server.program.read_text():
        return server.code("release", version, *words, given=given)
    # The version before does not know it yet. This is what it would do.
    clone = _clone(server)
    git(clone, "fetch", "--quiet", "--tags", "origin")
    folder = server.home / "next.by-hand"
    git(clone, "worktree", "prune")
    git(clone, "worktree", "add", "--quiet", "--detach", str(folder), version)
    server.program, before = folder / "infra" / "server" / "fieldops", server.program
    try:
        return server.code("take-over", str(clone), version, *words, given=given)
    finally:
        server.program = before
        git(clone, "worktree", "prune")


def _quickly(server: Package) -> None:
    """Whether the state stays good for two minutes is tried once, and not each time."""
    server.more["FIELDOPS_SETTLES"] = "1"
    server.more["FIELDOPS_WAIT"] = "1"


# --- The version before, and this one -----------------------------------------------------------


def test_a_release_while_people_work(server: Package) -> None:
    others = {one: id_ for one, id_ in _ids(server).items() if one in OTHERS}
    with People(server, 4) as people:
        time.sleep(5)
        code, said = _release(server, "v1.1.0", "--yes")
        time.sleep(5)
    print(said)
    print(people.said())
    assert code == 0, said
    assert _runs(server) == "v1.1.0"
    nothing_is_lost_and_nothing_twice(server, people.ways)
    assert server.alerts() == set()
    # What has not changed goes on: its people notice nothing.
    after = _ids(server)
    assert {one: id_ for one, id_ in others.items() if after[one] != id_} == {}
    if "THERE IS NO WAY BACK" not in said:
        assert people.api.longest < 8 and people.page.longest < 8, people.said()
    assert "was restored in a test" in server.script("backup", "list")


def test_back_to_the_version_before_while_people_work(server: Package) -> None:
    """The real one, with the database of this one."""
    before = _database(server)
    with People(server, 4, first=1100) as people:
        time.sleep(5)
        code, said = server.code("back")
        time.sleep(5)
    print(said)
    print(people.said())
    if "THERE IS NO WAY BACK" in said:
        # One of the new migrations says so, or the workflow or the messages are others.
        assert code == 1 and _runs(server) == "v1.1.0"
        return
    assert code == 0, said
    assert _runs(server) == "v1.0.0"
    assert _database(server) == before
    nothing_is_lost_and_nothing_twice(server, people.ways)
    assert people.api.longest < 8 and people.page.longest < 8, people.said()
    # It can make a backup of a database that is newer than itself.
    server.script("backup", "--before-release")

    _quickly(server)
    code, said = _release(server, "v1.1.0")
    assert code == 0, said
    assert _runs(server) == "v1.1.0"
    Way(server, 3).whole()  # type: ignore[arg-type]


def test_what_has_begun_ends_before_an_api_goes(server: Package) -> None:
    """As an answer of the assistant, which takes up to two minutes. Here a table is locked, so the
    requests to both wait while one of them is replaced."""
    before = server.inspect("api-1")["Id"]
    headers = server.person(ADMIN).headers

    def ask(_: int) -> int:
        return httpx2.get(f"{server.address}/api/v1/me", headers=headers, timeout=60).status_code

    with ThreadPoolExecutor(9) as pool:
        lock = pool.submit(
            server.sql,
            "BEGIN; LOCK TABLE users IN ACCESS EXCLUSIVE MODE; SELECT pg_sleep(6); COMMIT",
        )
        time.sleep(1)
        waiting = [pool.submit(ask, one) for one in range(8)]
        time.sleep(0.5)
        server.script("compose", "up", "-d", "--no-deps", "--force-recreate", "api-1")
        assert [one.result() for one in waiting] == [200] * 8
        lock.result()
    assert server.inspect("api-1")["Id"] != before
    server.wait(lambda: server.healthy("api-1"), "api-1 is healthy", 60)


# --- It breaks off ------------------------------------------------------------------------------


@pytest.fixture
def unchanged(server: Package) -> Iterator[None]:
    """Whatever happens in the test, this version goes on, and nobody has noticed anything."""
    _quickly(server)
    before = _ids(server)
    with People(server, 1, first=2000 + int(time.time()) % 100_000) as people:
        yield
    print(people.said())
    assert _runs(server) == "v1.1.0"
    assert _ids(server) == before
    assert sum(people.api.refused.values()) + sum(people.page.refused.values()) == 0
    assert not list(server.home.glob("next.*"))


@pytest.mark.parametrize(
    ("version", "why"),
    [
        ("v9.9.9", "has no tag v9.9.9"),
        ("", "Which version?"),
        ("--yes", "Which version?"),
        ("v1.0.0", "is older than v1.1.0"),
        ("v1.1.0", "v1.1.0 runs already"),
    ],
)
def test_a_version_that_is_none(server: Package, unchanged: None, version: str, why: str) -> None:
    code, said = server.code("release", version)
    assert code == 1 and why in said, said


def test_somebody_has_changed_a_file_of_the_server(
    server: Package, versions: Versions, unchanged: None
) -> None:
    versions.make("v1.2.0", after="v1.1.0", migrations={"9001": GOOD})
    path = _clone(server) / "infra" / "server" / "compose.yml"
    text = path.read_text()
    path.write_text(text + "# mine\n")
    code, said = server.code("release", "v1.2.0")
    assert path.read_text() == text + "# mine\n"
    path.write_text(text)
    assert code == 1 and "compose.yml" in said and "Nothing was changed" in said, said


def test_a_tag_that_has_moved(server: Package, versions: Versions, unchanged: None) -> None:
    """Two versions with one name: nobody could say which one runs."""
    git(versions.origin, "tag", "moved", "v1.1.0")
    git(_clone(server), "fetch", "--quiet", "--tags", "origin")
    git(versions.origin, "tag", "--force", "moved", "v1.2.0")
    try:
        code, said = server.code("release", "v1.2.0")
    finally:
        git(versions.origin, "tag", "-d", "moved")
        git(_clone(server), "tag", "-d", "moved")
    assert code == 1 and "a tag there has moved" in said, said


def test_a_new_secret_must_count_first(server: Package, unchanged: None) -> None:
    """Otherwise a new API would have the new password, and Redis the old one."""
    (server.home / "restart-all").touch()
    try:
        code, said = server.code("release", "v1.2.0")
    finally:
        (server.home / "restart-all").unlink()
    assert code == 1 and "First: fieldops start" in said, said


def test_too_little_space_and_something_critical_stop_it_first(
    server: Package, unchanged: None
) -> None:
    server.more["FIELDOPS_LEAST_GB"] = "100000"
    code, said = server.code("release", "v1.2.0")
    del server.more["FIELDOPS_LEAST_GB"]
    assert code == 1 and "GB are free" in said, said
    # An open restore is critical after four hours.
    server.sql(
        "INSERT INTO restores (id, backup, data_until, restored_at)"
        " VALUES (gen_random_uuid(), 'made-up', now(), now() - interval '5 hours')"
    )
    try:
        code, said = server.code("release", "v1.2.0")
    finally:
        server.sql("DELETE FROM restores WHERE backup = 'made-up'")
    assert code == 1 and "restore_open" in said and "--anyway" in said, said


def test_a_setting_that_the_new_version_needs(
    server: Package, versions: Versions, unchanged: None
) -> None:
    versions.make(
        "v1.2.1",
        after="v1.1.0",
        changes={
            "infra/server/compose.yml": (
                "    APP_ENV: ${APP_ENV:-production}\n    FRONTEND_URL",
                "    NEW_THING: ${NEW_THING:?}\n    APP_ENV: ${APP_ENV:-production}\n"
                "    FRONTEND_URL",
            )
        },
    )
    code, said = server.code("release", "v1.2.1")
    assert code == 1 and "NEW_THING" in said and "Nothing was changed" in said, said


def test_the_images_cannot_be_built(server: Package, versions: Versions, unchanged: None) -> None:
    versions.make(
        "v1.2.2",
        after="v1.1.0",
        changes={"infra/server/app.Dockerfile": ("USER 10001:10001\n", "RUN false\n")},
    )
    code, said = server.code("release", "v1.2.2")
    assert code == 1 and "v1.1.0 goes on as before" in said, said


def test_without_a_backup_there_is_no_release(server: Package, unchanged: None) -> None:
    """Somebody has lost the key."""
    path = server.home / "secrets" / "backup_key"
    key = path.read_text()
    server.write_secret("backup_key", "not a key\n")
    try:
        code, said = server.code("release", "v1.2.0")
    finally:
        server.write_secret("backup_key", key)
    assert code == 1 and "Without a backup there is no release" in said, said
    assert _database(server) != "9001"


def test_a_migration_fails_after_a_good_one(
    server: Package, versions: Versions, unchanged: None
) -> None:
    """The first change stays, and the old version works with it."""
    versions.make(
        "v1.2.3", after="v1.1.0", migrations={"9001": GOOD, "9002": "SELECT 1/0 FROM users"}
    )
    code, said = server.code("release", "v1.2.3")
    assert code == 1 and "The database is complete at 9001" in said, said
    assert "v1.1.0 goes on with it as before" in said
    assert _database(server) == "9001"


def test_the_program_of_the_migration_is_killed(
    server: Package, versions: Versions, unchanged: None
) -> None:
    """In the middle of one that has changed something already. Nothing of it is there."""
    versions.make(
        "v1.2.4",
        after="v1.1.0",
        migrations={
            "9001": GOOD,
            "9002": "INSERT INTO made_up VALUES (1); SELECT pg_sleep(60)",
        },
    )
    going = server.begin("release", "v1.2.4")
    asleep = "SELECT pid FROM pg_stat_activity WHERE query LIKE '%pg_sleep(60)%' AND state='active'"
    asleep += " AND pid <> pg_backend_pid()"
    server.wait(lambda: server.sql(asleep), "the migration has begun", 240)
    (container,) = server.docker(
        "ps", "-q", "--filter", f"name={server.name}-owner-run"
    ).splitlines()
    server.docker("kill", container)
    said = going.communicate(timeout=120)[0]
    assert going.returncode == 1 and "The database is complete at 9001" in said, said
    server.wait(lambda: not server.sql(asleep), "PostgreSQL has noticed it", 90)
    assert _database(server) == "9001" and server.number("SELECT count(*) FROM made_up") == 0


def test_an_api_that_does_not_start(server: Package, versions: Versions) -> None:
    """The workers are new already. The script puts the old ones back, and one API answered all the
    time."""
    _quickly(server)
    versions.make(
        "v1.2.5",
        after="v1.1.0",
        migrations={"9001": GOOD},
        changes={
            "backend/app/main.py": (
                "app = create_app()\n",
                'raise RuntimeError("made up")\n',
            )
        },
    )
    with People(server, 2, first=3000) as people:
        code, said = server.code("release", "v1.2.5")
    print(people.said())
    assert code == 1 and "The last lines of api-1" in said and "v1.1.0 runs again" in said, said
    assert _runs(server) == "v1.1.0"
    nothing_is_lost_and_nothing_twice(server, people.ways)
    assert people.api.longest < 8, people.said()


def test_a_program_that_runs_and_does_nothing(server: Package, versions: Versions) -> None:
    """Docker thinks that all is well. Nobody has seen the dispatcher, so the old one comes back."""
    _quickly(server)
    versions.make(
        "v1.2.6",
        after="v1.1.0",
        migrations={"9001": GOOD},
        changes={
            "backend/app/commands/start.py": (
                '(*_PYTHON, "app.commands", "dispatch-outbox", "--watch")',
                '(sys.executable, "-c", "import time; time.sleep(9999)")',
            )
        },
    )
    server.more["FIELDOPS_ALIVE"] = "75"
    code, said = server.code("release", "v1.2.6")
    del server.more["FIELDOPS_ALIVE"]
    assert code == 1 and "Not seen" in said and "dispatcher" in said, said
    assert _runs(server) == "v1.1.0"
    Way(server, 4).whole()  # type: ignore[arg-type]


# --- The person or the computer goes away ---------------------------------------------------------


def _until(server: Package, step: str) -> None:
    def is_there() -> bool:
        path = server.home / "release-is-open"
        return path.exists() and path.read_text().startswith(step)

    server.wait(is_there, f"the step {step}", 300)


def test_the_connection_is_closed_in_the_middle(server: Package) -> None:
    """The terminal is gone, and somebody has pressed Ctrl+C before. It goes to its end."""
    _quickly(server)
    going = server.begin("release", "v1.2.0")
    _until(server, "programs")
    os.killpg(going.pid, signal.SIGINT)
    time.sleep(1)
    os.killpg(going.pid, signal.SIGHUP)
    assert going.stdout is not None
    going.stdout.close()
    assert going.wait(300) == 0
    assert _runs(server) == "v1.2.0" and _database(server) == "9001"
    log = max((server.folder / "logs").glob("*-release-v1.2.0.log"))
    assert "v1.2.0 runs" in log.read_text()


def test_the_script_is_killed_and_the_release_goes_on(server: Package, versions: Versions) -> None:
    """As when the computer has lost its power. Both ways out of it work, and nothing else."""
    _quickly(server)
    versions.make("v1.3.0", after="v1.2.0", migrations={"9002": "CREATE TABLE another (id int)"})
    going = server.begin("release", "v1.3.0")
    _until(server, "programs")
    time.sleep(3)
    os.kill(going.pid, signal.SIGKILL)
    going.communicate(timeout=300)
    code, said = server.code("start")
    assert code == 1 and "fieldops back" in said and "fieldops release v1.3.0" in said, said
    assert "v1.2.0 to v1.3.0 broke off" in server.script("versions")

    code, said = server.code("back")
    assert code == 0, said
    assert _runs(server) == "v1.2.0"

    going = server.begin("release", "v1.3.0")
    _until(server, "programs")
    time.sleep(3)
    os.kill(going.pid, signal.SIGKILL)
    going.communicate(timeout=300)
    code, said = server.code("release", "v1.3.0")
    assert code == 0 and "goes on" in said, said
    assert _runs(server) == "v1.3.0"
    Way(server, 6).whole()  # type: ignore[arg-type]


def test_only_one_at_a_time(server: Package) -> None:
    lock = str(server.home / "lock")
    holder = subprocess.Popen(["flock", "--no-fork", lock, "sleep", "60"])  # noqa: S603, S607
    try:
        time.sleep(0.5)
        for command in (("release", "v1.3.0"), ("back",), ("start",), ("restore", "--yes")):
            code, said = server.code(*command)
            assert code == 1 and "is at work" in said, said
    finally:
        holder.kill()


def test_the_last_three_versions_stay(server: Package) -> None:
    tags = server.docker("image", "ls", "fieldops-app", "--format", "{{.Tag}}").splitlines()
    assert sorted(tags) == ["v1.1.0", "v1.2.0", "v1.3.0"]
    assert server.script("versions").split()[:2] == ["->", "v1.3.0"]


# --- There is no way back -------------------------------------------------------------------------

NEW_MESSAGES = {
    "backend/app/workers/jobs.py": ("ENVELOPE_VERSION = 2\n", "ENVELOPE_VERSION = 3\n"),
}


def test_a_version_without_a_way_back_says_so_first(server: Package, versions: Versions) -> None:
    """Other messages, and a change of the database that the old app does not survive."""
    _quickly(server)
    versions.make(
        "v2.0.0",
        after="v1.3.0",
        changes=NEW_MESSAGES,
        migrations={"9003": "ALTER TABLE complaints RENAME COLUMN description TO words_of_it"},
        oldest_app="None",
    )
    before, backups = _ids(server), server.script("backup", "list")
    code, said = server.code("release", "v2.0.0", given="yes\n")
    assert code == 1 and "THERE IS NO WAY BACK" in said, said
    assert "9003 changes the database" in said and "messages to the workers" in said
    assert "Nothing was changed" in said
    assert _ids(server) == before and server.script("backup", "list") == backups


def test_it_fails_and_the_old_one_cannot_go_on(server: Package, versions: Versions) -> None:
    """The app stays stopped, and says both ways. The first: a version that works."""
    _quickly(server)
    step = "ALTER TABLE restores RENAME COLUMN backup TO made_up; "
    step += "ALTER TABLE restores RENAME COLUMN made_up TO backup"
    versions.make(
        "v2.0.1",
        after="v1.3.0",
        changes=NEW_MESSAGES,
        migrations={"9003": step, "9004": "SELECT 1/0 FROM users"},
        oldest_app="None",
    )
    versions.make("v2.0.2", after="v2.0.1")
    path = versions.origin / MIGRATIONS / "9004_made_up.py"
    path.write_text(path.read_text().replace("SELECT 1/0 FROM users", "SELECT 1"))
    git(versions.origin, "commit", "--quiet", "--all", "-m", "repaired")
    git(versions.origin, "tag", "--force", "v2.0.2")

    late = Way(server, 9)  # type: ignore[arg-type]
    late.report()
    code, said = server.code("release", "v2.0.1", given="stop the app\n")
    assert code == 1 and "THE APP IS STOPPED" in said, said
    assert "fieldops release v2.0.1 (or a newer version)" in said
    assert _database(server) == "9003"
    assert not server.answers()
    # One while people worked, and one after the stop, so that nothing between is missing.
    newest, before, *_ = _backups(server)
    assert (newest[5], before[5]) == ("regular", "release")
    # The pages are there, and say that the app is not available.
    assert server.answers("/")
    code, said = server.code("back")
    assert code == 1 and "THERE IS NO WAY BACK" in said, said

    code, said = server.code("release", "v2.0.2", "--yes")
    assert code == 0, said
    assert _runs(server) == "v2.0.2" and _database(server) == "9004"
    # What was begun before goes on.
    late.assign()
    late.work()
    late.confirm()
    nothing_is_lost_and_nothing_twice(server, [late])


def test_the_way_back_with_a_backup(server: Package) -> None:
    """As in guides/release.md, "When there is no way back"."""
    code, said = server.code("back")
    assert code == 1 and "messages to the workers" in said and "Nothing was changed" in said, said
    assert _runs(server) == "v2.0.2"
    lost = Way(server, 10)  # type: ignore[arg-type]
    lost.report()
    # The newest ones are of the new version, also some that the old one made of a half changed
    # database. The script names the one that fits before it stops anything.
    server.script("backup")
    git(_clone(server), "checkout", "--quiet", "--detach", "v1.3.0")
    code, said = server.code("restore", given="restore\n")
    assert code == 1 and "Nothing was changed" in said, said
    assert server.answers()
    fits = re.search(r"or the backup (\S+), which is older", said)
    assert fits is not None, said
    # "start" belongs to the version that runs, whatever the folder shows.
    server.script("start")
    assert _runs(server) == "v2.0.2"
    git(_clone(server), "checkout", "--quiet", "--detach", "v1.3.0")
    said = server.script("restore", "--yes", fits[1])
    assert "Everything is back" in said, said
    assert _runs(server) == "v1.3.0" and _database(server) == "9002"
    gone = f"SELECT count(*) FROM complaints WHERE id = '{lost.complaint_id}'"  # noqa: S608
    assert server.number(gone) == 0
    Way(server, 12).whole()  # type: ignore[arg-type]


def test_an_installation_is_no_release(server: Package) -> None:
    """Somebody has used 'git pull', and then the command that they know."""
    before = _ids(server)
    git(_clone(server), "checkout", "--quiet", "--detach", "v2.0.2")
    code, said = server.code("install")
    assert code == 1 and "fieldops release" in said, said
    assert _ids(server) == before
    git(_clone(server), "checkout", "--quiet", "--detach", "v1.3.0")
