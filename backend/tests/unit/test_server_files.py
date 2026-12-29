"""The files of ``infra/server`` agree with the app and with each other (ADR 0016, Part I).

What they do on a server is in ``tests/server``, which needs Docker and ten minutes.
"""

import re
import sys
from pathlib import Path

import yaml

from app.api.middleware import body_limit
from app.commands.start import PROGRAMS
from app.config import NEEDS_CLERK, NEEDS_RESEND, Program
from app.infrastructure.checkpointing.factory import CHECKPOINT_SCHEMA
from app.infrastructure.database import rights

ROOT = Path(__file__).resolve().parents[3]
SERVER = ROOT / "infra" / "server"
COMPOSE = yaml.safe_load((SERVER / "compose.yml").read_text(encoding="utf-8"))
SERVICES = COMPOSE["services"]
MB = 1024 * 1024


def _text(path: str) -> str:
    return (ROOT / path).read_text(encoding="utf-8")


def _program(service: str) -> str | None:
    environment = SERVICES[service].get("environment") or {}
    found = environment.get("PROGRAM")
    return None if found is None else str(found)


def test_every_program_has_a_container_that_starts_it() -> None:
    started = {}
    for name, service in SERVICES.items():
        command = service.get("command") or []
        if "app.commands.start" in command:
            started[name] = command[-1]
            assert _program(name) == command[-1], name
    assert set(started.values()) == {program.value for program in PROGRAMS}
    assert sorted(started) == sorted({*started.values()} - {"api"} | {"api-1", "api-2"})
    by_hand = {name for name in SERVICES if _program(name)} - set(started)
    assert by_hand == {"commands", "owner"}
    assert {program.value for program in Program} == {*started.values(), *by_hand}


def test_each_key_goes_to_whoever_needs_it_and_to_nobody_else() -> None:
    def who(secret: str) -> set[str]:
        found = set()
        for name, service in SERVICES.items():
            for one in service.get("secrets") or []:
                source = one if isinstance(one, str) else one["source"]
                if source == secret:
                    found.add(_program(name) or name)
        return found

    assert who("clerk_secret_key") == {program.value for program in NEEDS_CLERK}
    assert who("resend_api_key") == {program.value for program in NEEDS_RESEND}
    assert who("owner_database_url") == {"owner"}
    assert who("backup_database_url") == {"backup"}
    assert who("backup_key") == {"backup", "commands", "owner"}
    assert "ingestion" not in who("openai_api_key")
    # Every file is used, and every used one is there.
    used = {
        one if isinstance(one, str) else one["source"]
        for service in SERVICES.values()
        for one in service.get("secrets") or []
    }
    assert used == set(COMPOSE["secrets"])


def test_only_the_proxy_is_open_and_the_others_have_no_way_out() -> None:
    assert [name for name, service in SERVICES.items() if service.get("ports")] == ["proxy"]
    assert {n for n, one in COMPOSE["networks"].items() if (one or {}).get("internal")} == {
        "data",
        "scan",
    }
    for name in ("postgres", "redis", "ingestion", "dispatcher", "beat", "backup", "owner"):
        assert set(SERVICES[name]["networks"]) <= {"data", "scan"}, name
    assert {name for name, one in SERVICES.items() if "scan" in (one.get("networks") or [])} == {
        "clamav",
        "ingestion",
    }
    # Whoever shares its second network could ask it too.
    assert [n for n, one in SERVICES.items() if "signatures" in (one.get("networks") or [])] == [
        "clamav"
    ]


def test_the_proxy_never_refuses_what_the_app_would_take() -> None:
    conf = _text("infra/server/web/nginx.conf")
    sizes = [
        int(size) * MB
        for size in re.findall(r"client_max_body_size (\d+)m;", conf)  # In the order of the file.
    ]
    app = [
        body_limit.MAX_BODY_BYTES,
        body_limit.MAX_UPLOAD_BYTES,
        body_limit.MAX_DOCUMENT_BODY_BYTES,
    ]
    assert len(sizes) == 3
    for proxy, own in zip(sizes, app, strict=True):
        assert own < proxy <= own + 2 * MB
    for path in (body_limit.UPLOAD_PATHS, body_limit.DOCUMENT_PATHS):
        assert f"location ~ ^{path.pattern}$ {{" in conf


def test_there_is_one_version_of_everything() -> None:
    python = _text("backend/.python-version").strip()
    dockerfile = _text("infra/server/app.Dockerfile")
    assert set(re.findall(r"FROM python:(\d+\.\d+)\.\d+-", dockerfile)) == {python}
    assert f'python_version = "{python}"' in _text("backend/pyproject.toml")
    assert f"{sys.version_info.major}.{sys.version_info.minor}" == python

    uv = re.search(r"uv==([\d.]+)", dockerfile)
    assert uv is not None and f'version: "{uv[1]}"' in _text(".github/workflows/scans.yml")

    allowed = set(re.findall(r"\| `([\w./-]+:[\w.-]+)` \|", _text("CLAUDE.md")))
    named = set(
        re.findall(r"^FROM (\S+:\S+)", dockerfile + _text("infra/server/web.Dockerfile"), re.M)
    )
    named |= {one["image"] for one in SERVICES.values() if "fieldops-" not in one["image"]}
    own = yaml.safe_load(_text("docker-compose.yml"))["services"].values()
    named |= {one["image"] for one in own}
    assert named <= allowed


def test_the_users_of_the_database_are_those_that_the_app_knows() -> None:
    users = _text("infra/server/postgres/users.sql")
    for name in (rights.OWNER, rights.APP, rights.BACKUP, rights.EMPTY_DATABASE):
        assert name in users
    assert CHECKPOINT_SCHEMA in rights._SCHEMAS


def test_the_example_has_every_setting_that_the_containers_read() -> None:
    read = set(re.findall(r"\$\{([A-Z_]+)", _text("infra/server/compose.yml")))
    example = set(re.findall(r"^([A-Z_]+)=", _text("infra/server/settings.example.env"), re.M))
    # Of the script and of tests.
    others = {"VERSION", "PROXY_VERSION", "FIELDOPS_PROJECT", "FIELDOPS_HOME", "HTTP_PORT"}
    others |= {"HTTPS_PORT", "ACME_SERVER", "CLAMAV_NO_FRESHCLAMD", "LLM_RESERVE_MODEL"}
    assert read - others == example
