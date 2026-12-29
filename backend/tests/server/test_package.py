"""The package for a server (ADR 0016, Phase 12, Part I), with the real script and images.

    uv run pytest -m server        needs Docker, root, 8 GB of memory and about 10 minutes

The tests run in this order: an empty place, the installation, people who work, an attack from
every side, programs that die, and everything lost and brought back.
"""

import json
import os
import re
import subprocess
import time
from functools import partial

import httpx2
import pytest

from tests.integration.failures.way import ADMIN, Way
from tests.pdfs import pdf
from tests.server.package import HTTP_PORT, HTTPS_PORT, PROGRAMS, VERSION, Package

pytestmark = pytest.mark.server
OURS = ("api-1", "api-2", "dispatcher", "beat", "general", "workflow", "ingestion", "backup")
PORTS = {"postgres": 5432, "redis": 6379, "clamav": 3310, "api-1": 8000, "api-2": 8000}


# --- The images -------------------------------------------------------------------------------


def _in_image(image: str, script: str) -> str:
    return subprocess.run(  # noqa: S603
        [
            *("docker", "run", "--rm", "--network", "none", "--user", "0", "--entrypoint", "sh"),
            *(f"{image}:{VERSION}", "-c", script),
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout


def test_an_empty_place_needs_its_settings_first(package: Package) -> None:
    """Nothing is running, and nothing was started without them."""
    package.fill_in(DOMAIN="")
    code, said = package.code("install")
    assert code == 1
    assert "DOMAIN is missing" in said
    package.fill_in(DOMAIN="localhost")
    assert package.docker("ps", "-aq", "--filter", f"name={package.name}-") == ""


@pytest.mark.parametrize(
    ("name", "bad", "said"),
    [
        ("clerk_secret_key", "", "CLERK_SECRET_KEY must be set"),
        ("resend_api_key", "", "EMAIL_SENDER=resend needs RESEND_API_KEY"),
        (
            "app_database_url",
            "postgresql+psycopg://fieldops_app:fieldops@postgres:5432/fieldops",
            "DATABASE_URL needs a password of at least 16 characters",
        ),
        ("redis_url", "redis://redis:6379/0", "REDIS_URL needs a password"),
    ],
)
def test_a_missing_or_weak_secret_stops_the_installation(
    package: Package, name: str, bad: str, said: str
) -> None:
    secret = package.home / "secrets" / name
    before = secret.read_text() if secret.exists() else None
    package.write_secret(name, bad or "\n")
    try:
        code, text = package.code("install")
    finally:
        if before is None:
            secret.unlink()
        else:
            package.write_secret(name, before)
    assert code == 1, text
    assert said in text
    assert "Nothing was started" in text
    if bad:
        assert bad not in text
    assert package.docker("ps", "-q", "--filter", f"name={package.name}-") == ""


def test_the_images_have_no_root_no_secret_and_no_tool_of_developers(package: Package) -> None:
    for image in ("fieldops-app", "fieldops-web"):
        config = json.loads(package.docker("inspect", f"{image}:{VERSION}"))[0]["Config"]
        assert config["User"] not in ("", "0", "root"), image
        for one in config["Env"]:
            assert not re.search(r"(?i)password|secret|token|api_key|proxy", one), image
        history = package.docker("history", "--no-trunc", f"{image}:{VERSION}")
        assert "BEGIN CERTIFICATE" not in history

        if image == "fieldops-app":
            # Otherwise the library of the search reports to Microsoft (ADR 0016).
            assert "ORT_DISABLE_TELEMETRY=1" in config["Env"]

    files = _in_image("fieldops-app", "find / -xdev -not -path '/proc/*' -type f").splitlines()
    assert "/app/app/main.py" in files and "/app/migrations/versions/0045_api_minutes.py" in files
    # Only what is named there. Packages may have parts called "tests".
    ours = [one for one in files if one.startswith("/app/") and "/venv/" not in one]
    assert {one.split("/")[2] for one in ours} == {"alembic.ini", "app", "migrations"}
    for one in files:
        name = one.rsplit("/", 1)[-1]
        assert not re.fullmatch(r"\.env(\..*)?|.*\.key|id_rsa|\.git-credentials|\.npmrc", name), one
    packages = {
        one.split("/")[6].split("-")[0]
        for one in files
        if one.startswith("/app/venv/lib/python3.13/site-packages/") and ".dist-info/" in one
    }
    assert {"fastapi", "celery", "pymupdf"} <= {one.lower() for one in packages}
    assert not packages & {"pytest", "mypy", "ruff", "pre_commit", "pip", "uv", "coverage"}
    for program in ("pip", "uv", "gcc", "git", "curl", "node", "psql"):
        assert _in_image("fieldops-app", f"command -v {program} || true") == "", program

    web = _in_image("fieldops-web", "find /usr/share/fieldops /etc/fieldops -type f").splitlines()
    assert "/usr/share/fieldops/web/index.html" in web
    assert not [one for one in web if one.endswith((".map", ".ts", ".tsx")) or ".env" in one]
    assert _in_image("fieldops-web", "command -v node npm || true") == ""


# --- The installation -------------------------------------------------------------------------


@pytest.fixture(scope="module")
def server(package: Package) -> Package:
    """One command, and everything runs. The demo people live there."""
    said = package.script("install")
    assert "IMPORTANT: a new key for the backups" in said
    package.move_in()
    return package


def test_one_command_and_everything_is_healthy(server: Package) -> None:
    for program in PROGRAMS:
        state = server.inspect(program)["State"]
        assert state["Status"] == "running", program
        assert state.get("Health", {}).get("Status", "healthy") == "healthy", program
    # The scanner needs a moment, and is asked once a minute.
    server.wait(lambda: server.alerts() == set(), "the state is good", 150)
    # A backup was made by itself, and really restored as a test.
    assert "was restored in a test" in server.script("backup", "list")


def test_doing_it_again_changes_nothing(server: Package) -> None:
    before = {one: (server.home / "secrets" / one).read_bytes() for one in server.secrets()}
    ids = {program: server.inspect(program)["Id"] for program in PROGRAMS}
    people = server.number("SELECT count(*) FROM users")
    assert "IMPORTANT" not in server.script("install")
    after = {one: (server.home / "secrets" / one).read_bytes() for one in server.secrets()}
    assert after == before
    assert {program: server.inspect(program)["Id"] for program in PROGRAMS} == ids
    assert server.number("SELECT count(*) FROM users") == people


# --- Protections ------------------------------------------------------------------------------


@pytest.mark.parametrize("program", PROGRAMS)
def test_each_container_can_do_as_little_as_possible(server: Package, program: str) -> None:
    found = server.inspect(program)
    host = found["HostConfig"]
    assert host["ReadonlyRootfs"] and not host["Privileged"]
    assert host["CapDrop"] == ["ALL"] and not host["CapAdd"]
    assert "no-new-privileges:true" in host["SecurityOpt"]
    assert host["RestartPolicy"]["Name"] == "unless-stopped"
    assert host["Memory"] > 0
    # Nobody gets the socket of Docker: whoever has it is root.
    assert not [one for one in found["Mounts"] if "docker.sock" in one.get("Source", "")]
    # And really, not only as it is written down. The first one is the title.
    users = server.docker("top", server.container(program), "-eo", "uid,pid").splitlines()[1:]
    assert users and all(line.split()[0] != "0" for line in users), users


def test_no_secret_is_in_the_environment_or_in_a_log(server: Package) -> None:
    secrets = []
    for name in server.secrets():
        text = (server.home / "secrets" / name).read_text().strip()
        secrets += [text] if "://" not in text else [text.split(":")[2].split("@")[0]]
    assert len(secrets) >= 8 and all(len(one) > 15 for one in secrets)
    for program in PROGRAMS:
        everything = json.dumps(server.inspect(program)) + server.docker(
            "logs", server.container(program)
        )
        for secret in secrets:
            assert secret not in everything, program


def test_each_program_has_only_its_own_secrets(server: Package) -> None:
    has = {
        program: {
            one["Destination"].removeprefix("/run/secrets/")
            for one in server.inspect(program)["Mounts"]
            if one["Destination"].startswith("/run/secrets/")
        }
        for program in PROGRAMS
    }
    work = {"database_url", "redis_url"}
    assert has == {
        "proxy": set(),
        "api-1": {*work, "clerk_secret_key", "openai_api_key"},
        "api-2": {*work, "clerk_secret_key", "openai_api_key"},
        "dispatcher": work,
        "beat": work,
        "general": {*work, "clerk_secret_key", "resend_api_key"},
        "workflow": {*work, "openai_api_key"},
        # It opens the files of strangers.
        "ingestion": work,
        "backup": {*work, "backup_key"},
        "postgres": {"postgres_password"},
        "redis": {"redis_conf"},
        "clamav": set(),
    }
    # The same name, and another user of the database.
    for program in OURS:
        user = "fieldops_backup" if program == "backup" else "fieldops_app"
        said = server.python(
            program,
            "from app.config import Settings; from sqlalchemy.engine import make_url;"
            "print(make_url(Settings().database_url.get_secret_value()).username)",
        )
        assert said == user, program


def test_from_outside_only_the_proxy_can_be_reached(server: Package) -> None:
    published = {
        program: sorted(
            int(one["HostPort"])
            for ports in (server.inspect(program)["NetworkSettings"]["Ports"] or {}).values()
            for one in ports or []
        )
        for program in PROGRAMS
    }
    assert {name: ports for name, ports in published.items() if ports} == {
        "proxy": [HTTP_PORT, HTTPS_PORT]
    }
    # Another container of this computer tries each address that each service has.
    targets = [
        (network["IPAddress"], port)
        for program, port in PORTS.items()
        for network in server.inspect(program)["NetworkSettings"]["Networks"].values()
    ]
    assert len(targets) > 5
    said = subprocess.run(  # noqa: S603
        [
            *("docker", "run", "--rm", f"fieldops-app:{VERSION}", "python", "-c", _TRIES),
            json.dumps([*targets, *((address, 22) for address, _ in targets)]),
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    assert json.loads(said) == []


_TRIES = """
import json, socket, sys
from concurrent.futures import ThreadPoolExecutor
def reached(target):
    try:
        socket.create_connection(tuple(target), timeout=3).close()
        return True
    except OSError:
        return False
targets = json.loads(sys.argv[1])
with ThreadPoolExecutor(32) as pool:
    print(json.dumps([t for t, yes in zip(targets, pool.map(reached, targets)) if yes]))
"""


def test_who_can_reach_whom_inside(server: Package) -> None:
    def can(program: str, host: str, port: int) -> bool:
        said = server.python(program, _TRIES, json.dumps([[host, port]]))
        return bool(json.loads(said))

    assert can("ingestion", "clamav", 3310) and can("ingestion", "postgres", 5432)
    assert can("general", "api.clerk.com", 443) and can("api-1", "clerk.example.test", 443)
    # The worker that opens the files of strangers can tell nobody.
    for host in ("api.clerk.com", "api.resend.com", "proxy", "1.1.1.1", "api-1"):
        assert not can("ingestion", host, 8443 if host == "proxy" else 443), host
    # Only this worker asks the scanner, which knows no password.
    for program in ("api-1", "general", "backup"):
        assert not can(program, "clamav", 3310), program
    for program in ("dispatcher", "beat", "backup"):
        assert not can(program, "api.clerk.com", 443), program


def test_the_app_cannot_switch_off_the_protection_of_the_audit(server: Package) -> None:
    """With the password that the API really has."""
    assert server.number("SELECT count(*) FROM audit_events") > 0
    for attack in (
        "ALTER TABLE audit_events DISABLE TRIGGER USER",
        "UPDATE audit_events SET action = 'x'",
        "TRUNCATE audit_events",
        "SET ROLE fieldops_owner",
        "SET session_replication_role = replica",
    ):
        said = server.python("api-1", _SQL, attack)
        assert said in ("InsufficientPrivilege", "RaiseException"), attack


_SQL = """
import sys, psycopg
from app.config import Settings
from app.infrastructure.checkpointing.factory import checkpoint_conninfo
try:
    with psycopg.connect(checkpoint_conninfo(Settings())) as connection:
        connection.execute(sys.argv[1])
    print("done")
except psycopg.Error as error:
    print(type(error).__name__)
"""


def test_a_program_with_the_wrong_user_does_not_start(server: Package) -> None:
    """Somebody has put the owner into the place of the app."""
    secrets = server.home / "secrets"
    right = (secrets / "app_database_url").read_text()
    server.write_secret("app_database_url", (secrets / "owner_database_url").read_text())
    try:
        said = server.docker(
            *("run", "--rm", "--network", f"{server.name}_data", "--env-file", "/dev/null"),
            *("-v", f"{secrets}/app_database_url:/run/secrets/database_url:ro"),
            *("-v", f"{secrets}/redis_url:/run/secrets/redis_url:ro"),
            *(f"-e{one}" for one in server.inspect("beat")["Config"]["Env"]),
            # It ends at once. If not, it would run for ever.
            *(f"fieldops-app:{VERSION}", "timeout", "40"),
            *("python", "-m", "app.commands.start", "beat"),
            check=False,
        )
    finally:
        server.write_secret("app_database_url", right)
    assert "could switch off the protection of the audit" in said


# --- The proxy --------------------------------------------------------------------------------


def test_the_proxy_gives_out_the_app_with_its_headers(server: Package) -> None:
    page = httpx2.get(f"{server.address}/some/page/of/the/app", timeout=10)
    assert page.status_code == 200 and '<div id="root">' in page.text
    assert page.headers["cache-control"] == "no-cache"
    assert "max-age=31536000" in page.headers["strict-transport-security"]
    assert page.headers["x-content-type-options"] == "nosniff"
    assert "frame-ancestors 'none'" in page.headers["content-security-policy"]
    script = re.search(r'src="(/assets/[^"]+)"', page.text)
    assert script is not None
    asset = httpx2.get(f"{server.address}{script[1]}", timeout=10)
    assert "immutable" in asset.headers["cache-control"]
    assert asset.headers["x-content-type-options"] == "nosniff"
    # A file that is gone is not the first page: a browser would try to run it.
    assert httpx2.get(f"{server.address}/assets/gone.js", timeout=10).status_code == 404
    key = httpx2.get(f"{server.address}/config.js", timeout=10).text
    assert "pk_test_" in key and "sk_" not in key


def test_http_leads_to_https_and_strangers_get_nothing(server: Package) -> None:
    here = f"http://localhost:{HTTP_PORT}"
    moved = httpx2.get(f"{here}/a?b=1", follow_redirects=False, timeout=10)
    assert (moved.status_code, moved.headers["location"]) == (301, "https://localhost/a?b=1")
    with pytest.raises(httpx2.TransportError):
        httpx2.get(here, headers={"Host": "other.example.com"}, timeout=10)
    for path, status in (
        ("/health/live", 200),
        ("/health/ready", 404),
        ("/api/v1/me", 401),
    ):
        assert httpx2.get(f"{server.address}{path}", timeout=10).status_code == status, path
    # The description of the API is for developers.
    assert '<div id="root">' in httpx2.get(f"{server.address}/openapi.json", timeout=10).text


def test_a_request_that_is_too_large_is_stopped_at_the_door(server: Package) -> None:
    def send(path: str, megabytes: int) -> httpx2.Response:
        return httpx2.post(
            f"{server.address}/api/v1{path}", content=b"x" * megabytes * 1024 * 1024, timeout=60
        )

    for path, fits, too_much in (
        ("/complaints", 4, 7),
        ("/complaints/x/files", 9, 12),
        ("/knowledge/documents", 49, 52),
    ):
        answer = send(path, too_much)
        assert answer.status_code == 413, path
        assert answer.json()["error"]["code"] == "PAYLOAD_TOO_LARGE"
        assert answer.json()["error"]["request_id"] is None  # Of the proxy itself.
        assert send(path, fits).status_code == 401, path


def test_one_address_cannot_keep_the_app_busy(server: Package) -> None:
    """More than 50 requests a second are too many, after 200 at once."""
    with httpx2.Client(http2=False, timeout=20) as client:
        codes = [client.get(f"{server.address}/config.js").status_code for _ in range(1200)]
        refused = client.get(f"{server.address}/api/v1/me")
    assert codes[:150] == [200] * 150
    if 429 not in codes:
        pytest.fail(f"never refused in {len(codes)} requests")
    if refused.status_code == 429:
        assert refused.json()["error"]["code"] == "RATE_LIMITED"
        assert refused.headers["retry-after"] == "5"
    time.sleep(5)
    assert httpx2.get(f"{server.address}/config.js", timeout=10).status_code == 200
    # Whoever looks after the server sees who it was, and nothing about anybody else.
    lines = [
        json.loads(line)
        for line in server.docker("logs", server.container("proxy")).splitlines()
        if line.startswith("{")
    ]
    assert {429, 413} <= {line["status"] for line in lines}
    assert all(line["address"] for line in lines)
    assert not [line for line in lines if line["status"] in (200, 301, 401, 404)]


# --- People work ------------------------------------------------------------------------------


def test_complaints_go_their_whole_way(server: Package) -> None:
    Way(server, 0).whole()  # type: ignore[arg-type]  # It uses only what is in a package too.
    way = Way(server, 2)  # type: ignore[arg-type]
    way.report()
    way.refuse()
    server.wait(lambda: server.told("email"), "an email")
    (email,) = server.told("email")
    assert "not accepted" in email["subject"] and email["from"] == "FieldOps <hello@fieldops.test>"
    assert server.mistakes == []


def test_a_pdf_is_scanned_and_opened_without_a_network(server: Package) -> None:
    """The real scanner, and the block for the process that opens it, in a container."""
    way = Way(server, 1)  # type: ignore[arg-type]
    way.report()
    manual = ("manual.pdf", pdf(), "application/pdf")
    file_id = way.customer.send(f"{way.path}/files", file=manual)["id"]
    status = f"SELECT status FROM evidence_items WHERE id = '{file_id}'"  # noqa: S608
    server.wait(lambda: server.sql(status) == [("available",)], "the scan of the file", 120)

    details = {
        "title": "Valve V-1",
        "doc_type": "manual",
        "publisher": "Acme",
        "revision": "Rev. A",
        "equipment": [{"manufacturer": "Acme", "model": "V-1"}],
    }
    form = {"details": json.dumps(details)}
    answer = server.person(ADMIN).until_answered("/knowledge/documents", file=manual, form=form)
    assert answer.status_code in (200, 201, 202), answer.text
    done = "SELECT count(*) FROM ingestion_jobs WHERE status IN ('queued', 'processing')"
    server.wait(lambda: server.number(done) == 0, "the check of the document", 180)
    # Without EMBEDDER it is read, and cannot be published. What matters here: it was opened.
    assert server.number("SELECT count(*) FROM knowledge_doc_versions WHERE page_count = 1") == 1
    said = server.python("ingestion", _BLOCK)
    assert said == "PermissionError"


_BLOCK = """
from app.infrastructure.knowledge.process_limits import limit_this_process
import socket
limit_this_process(memory_bytes=4 * 1024**3, cpu_seconds=10)
try:
    socket.socket()
    print("a network")
except OSError as error:
    print(type(error).__name__)
"""


def test_an_invitation_reaches_clerk(server: Package) -> None:
    said = server.script(
        *("run", "create-organization", "--name", "Acme Service"),
        *("--admin-name", "Sara Khan", "--admin-email", "sara@example.test"),
    )
    assert "Invitation sent" in said
    (invitation,) = server.told("invitation")
    assert invitation["redirect_url"] == "https://localhost/accept-invitation"


def test_the_logs_of_each_program_can_be_read(server: Package) -> None:
    said = [
        json.loads(line)
        for program in ("api-1", "api-2")
        for line in server.script("logs", program).splitlines()
        if line.startswith("{")
    ]
    requests = [one for one in said if one["message"] == "request finished"]
    assert {"/api/v1/complaints", "/api/v1/reviews/{review_id}"} <= {o["route"] for o in requests}
    # In turn: each of the two gets about the same.
    each = [len(server.script("logs", one).splitlines()) for one in ("api-1", "api-2")]
    assert min(each) > max(each) / 3
    assert "ready" in server.script("logs", "workflow")


@pytest.mark.skipif(
    os.environ.get("FIELDOPS_LOG_DRIVER") != "journald", reason="needs the journal of systemd"
)
def test_the_journal_keeps_them_for_30_days(server: Package) -> None:
    used = subprocess.run(
        ["systemd-analyze", "cat-config", "systemd/journald.conf"],  # noqa: S607
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    for one in ("MaxRetentionSec=30day", "MaxFileSec=1day", "Storage=persistent"):
        assert re.search(f"^{one}$", used, re.M), one
    # They are still there when the container is gone, as after a release.
    before = server.script("logs", "beat")
    starts = before.count("beat: Starting")
    assert starts >= 1
    server.script("compose", "up", "-d", "--force-recreate", "--no-deps", "beat")
    # The new one needs some seconds until its first line.
    server.wait(
        lambda: server.script("logs", "beat").count("beat: Starting") > starts, "a new line", 60
    )
    assert server.script("logs", "beat").startswith(before)


# --- Programs die -----------------------------------------------------------------------------


@pytest.mark.parametrize("program", PROGRAMS)
def test_who_is_killed_comes_back(server: Package, program: str) -> None:
    before = server.inspect(program)
    # From inside. After `docker kill`, Docker thinks that somebody wants it to be gone.
    os.kill(before["State"]["Pid"], 9)

    def is_back() -> bool:
        state = server.inspect(program)["State"]
        return (
            state["Status"] == "running"
            and state["Pid"] not in (0, before["State"]["Pid"])
            and state.get("Health", {}).get("Status", "healthy") == "healthy"
        )

    server.wait(is_back, f"{program} is back", 120)
    assert server.inspect(program)["Id"] == before["Id"]
    server.wait(server.answers, "the app answers", 30)


def test_what_ends_inside_of_a_container_ends_the_container(server: Package) -> None:
    """The scanner has a second program beside it, and an API a watchdog above it."""
    for program, name in (("clamav", "clamd"), ("api-1", "uvicorn")):
        before = server.inspect(program)["State"]["Pid"]
        (pid,) = [
            int(line.split()[0])
            for line in server.docker(
                "top", server.container(program), "-eo", "pid,args"
            ).splitlines()
            if name in line and "app.commands.start" not in line and "sh /start" not in line
        ]
        os.kill(pid, 9)
        server.wait(partial(_is_another, server, program, before), f"{program} is back", 60)


def _is_another(server: Package, program: str, before: int) -> bool:
    return server.inspect(program)["State"]["Pid"] not in (0, before)


def test_an_api_that_hangs_is_started_again(server: Package) -> None:
    """Docker does nothing about it. The watchdog does, and meanwhile the other one works."""
    before = server.inspect("api-2")["State"]["Pid"]
    (pid,) = [
        int(line.split()[0])
        for line in server.docker("top", server.container("api-2"), "-eo", "pid,args").splitlines()
        if "uvicorn" in line
    ]
    os.kill(pid, 19)  # SIGSTOP: it is there, and does nothing any more.
    slowest = 0.0
    end = time.monotonic() + 120
    while server.inspect("api-2")["State"]["Pid"] in (0, before):
        assert time.monotonic() < end, "it still hangs"
        began = time.monotonic()
        assert httpx2.get(f"{server.address}/api/v1/me", timeout=30).status_code in (401, 503)
        slowest = max(slowest, time.monotonic() - began)
        time.sleep(0.5)
    print(f">> the slowest answer meanwhile: {slowest:.1f} seconds")
    server.wait(lambda: server.healthy("api-2"), "api-2 is healthy", 90)


@pytest.mark.skipif("RESTART_DOCKER" not in os.environ, reason="stops every container here")
def test_after_a_restart_of_docker_everything_is_there(server: Package) -> None:
    people = server.number("SELECT count(*) FROM users")
    subprocess.run(  # noqa: S602 - the command of whoever runs this test
        os.environ["RESTART_DOCKER"], shell=True, check=True
    )
    server.wait(lambda: all(map(server.healthy, PROGRAMS)), "everybody is back", 240)
    assert server.number("SELECT count(*) FROM users") == people
    Way(server, 3).whole()  # type: ignore[arg-type]


# --- Changes of the settings ------------------------------------------------------------------


def test_new_passwords_count_after_a_start(server: Package) -> None:
    old = server.docker("exec", server.container("api-1"), "cat", "/run/secrets/database_url")
    server.script("secret", "new", "database")
    server.script("secret", "new", "redis")
    server.script("start")
    new = server.docker("exec", server.container("api-1"), "cat", "/run/secrets/database_url")
    assert new != old
    Way(server, 4).whole()  # type: ignore[arg-type]


def test_a_bad_setting_changes_nothing_on_a_running_server(server: Package) -> None:
    ids = {program: server.inspect(program)["Id"] for program in PROGRAMS}
    server.fill_in(AGENTS_OFF="", EMAIL_FROM="")
    code, said = server.code("start")
    server.fill_in(EMAIL_FROM="FieldOps <hello@fieldops.test>")
    assert code == 1 and "EMAIL_FROM" in said and "Nothing was changed" in said
    assert {program: server.inspect(program)["Id"] for program in PROGRAMS} == ids
    assert server.answers()


# --- Everything is lost -----------------------------------------------------------------------


def test_everything_is_lost_and_comes_back(server: Package) -> None:
    """All volumes, as with a new disk. Only the backups and /etc/fieldops are left."""
    way = Way(server, 5)  # type: ignore[arg-type]
    way.report()
    server.script("backup", "--before-release")
    counts = {
        table: server.number(f"SELECT count(*) FROM {table}")  # noqa: S608 - our own names
        for table in ("complaints", "users", "evidence_items", "work_orders")
    }
    server.script("compose", "--profile", "by-hand", "down", "-v")

    # `install` alone would make an empty app, and its first backup would be the newest one.
    code, said = server.code("install")
    assert code == 1 and "has backups" in said

    said = server.script("restore", "--yes")
    assert "Everything is back" in said, said[-3000:]
    for table, count in counts.items():
        assert server.number(f"SELECT count(*) FROM {table}") == count, table  # noqa: S608
    assert server.python("api-1", _SQL, "TRUNCATE audit_events") == "InsufficientPrivilege"
    answer = way.customer.until_answered(f"{way.path}/files")
    assert answer.status_code in (200, 405)
    way.assign()
    way.work()
    way.confirm()
    server.wait(lambda: server.alerts() == set(), "the state is good", 180)
    # Nobody else on this computer may look into the backups.
    assert server.backups.stat().st_mode & 0o077 == 0


def test_a_restore_on_a_running_server_keeps_what_was_there(server: Package) -> None:
    """Somebody can still look into the old database, and nothing is written over."""
    server.script("backup")
    before = server.number("SELECT count(*) FROM complaints")
    late = Way(server, 6)  # type: ignore[arg-type]
    late.report()
    code, said = server.code("restore", given="yes\n")
    assert code == 1 and "Nothing was changed" in said
    assert server.answers()

    server.script("restore", "--yes")
    assert server.number("SELECT count(*) FROM complaints") == before
    ((old,),) = server.sql("SELECT datname FROM pg_database WHERE datname LIKE 'fieldops_old_%'")
    lost = server.docker(
        *("exec", server.container("postgres"), "psql", "-U", "postgres", "-d", old, "-Atc"),
        f"SELECT count(*) FROM complaints WHERE id = '{late.complaint_id}'",  # noqa: S608
    )
    assert lost == "1"
    folders = server.docker("exec", server.container("general"), "ls", "/data/files").split()
    assert "current" in folders and old.replace("fieldops_old_", "old-") in folders
    Way(server, 7).whole()  # type: ignore[arg-type]
