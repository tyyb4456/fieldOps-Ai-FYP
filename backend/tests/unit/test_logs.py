"""No personal data in the logs, and one problem is not a hundred lines (ADR 0016).

``integration/test_logs.py`` sends made-up data through the whole app. Here are the parts.
"""

import ast
import io
import json
import logging
import sys
import threading
import warnings
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from app.api.errors import DATABASE
from app.api.middleware.request_context import ids_in_path
from app.common.exceptions import ServiceUnavailableError
from app.config import AppEnv, Settings
from app.infrastructure.observability.context import (
    add_log_fields,
    current_log_fields,
    current_request_id,
    log_fields,
)
from app.infrastructure.observability.logging import (
    LOG_FIELDS,
    JsonFormatter,
    _NotAgainAndAgain,
    configure_logging,
    log_crashes,
    without_personal,
)
from app.infrastructure.observability.outages import Outage
from app.main import create_app
from tests.signed_in import SIGNED_IN, app_for_everybody

APP = Path(__file__).resolve().parents[2] / "app"
SERVER = JsonFormatter(env="production", include_exception_messages=False)

PERSONAL = {
    "email": "sara.khan@example.com",
    "phone": "0300-1234567",
    "phone with a country": "+92 300 1234567",
    "phone without a plus": "923001234567",
    "password in an address": "postgresql://fieldops:hunter2@db/fieldops",
    "password in an address of redis": "redis://:hunter2@cache:6379/0",
    "token": "eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiJ1c2VyIn0.c2lnbmF0dXJl",
    "header": "Bearer abcdef123456",
    "key of clerk": "sk_test_abcdefgh12345678",
    "key of resend": "re_abcdefgh_12345678",
    "key of a model": "sk-abcdefgh12345678",
}


def _line(record: logging.LogRecord, formatter: JsonFormatter = SERVER) -> dict[str, Any]:
    found: dict[str, Any] = json.loads(formatter.format(record))
    return found


def _record(name: str, message: str, *args: Any, **extra: Any) -> logging.LogRecord:
    return logging.getLogger(name).makeRecord(name, 20, "f", 1, message, args, None, extra=extra)


@pytest.fixture
def lines(monkeypatch: pytest.MonkeyPatch) -> Iterator[io.StringIO]:
    """What a server would write."""
    configure_logging(level="INFO", env="production", include_exception_messages=False)
    output = io.StringIO()
    handler = next(h for h in logging.getLogger().handlers if h.get_name() == "fieldops-json")
    monkeypatch.setattr(handler, "stream", output)
    yield output


def _read(output: io.StringIO) -> list[dict[str, Any]]:
    return [json.loads(line) for line in output.getvalue().splitlines()]


# --- What is written ------------------------------------------------------------------------


@pytest.mark.parametrize("name", PERSONAL)
def test_what_looks_personal_or_secret_is_removed_from_any_text(name: str) -> None:
    text = PERSONAL[name]

    for shown in (
        without_personal(f"before {text}, after"),
        json.dumps(_line(_record("app.x", "m", error=f"it was {text}"))),
        json.dumps(_line(_record("library", f"it was {text}"))),
    ):
        assert "[removed]" in shown
        for part in ("sara", "1234567", "hunter2", "eyJ", "abcdef"):
            assert part not in shown


def test_ids_times_and_numbers_stay() -> None:
    for text in (
        str(uuid4()),
        "12345678-1234-4234-8234-123456789012",
        "2026-12-28 08:17:16.440154",
        "FO-123",
        "localhost:6399",
        "gpt-5.5-mini",
        "general.close_unconfirmed_complaints",
    ):
        assert _line(_record("app.x", "m", problem=text))["problem"] == text


def test_a_field_for_an_id_holds_only_an_id() -> None:
    """Events from before this rule can still have the request ID of a client."""
    good = [str(uuid4()), f"req_{uuid4().hex}"]
    for text in good:
        assert _line(_record("app.x", "m", request_id=text))["request_id"] == text
    line = _line(_record("app.x", "m", request_id="Sara-Khan", chunk_ids=[good[0], "Sara Khan"]))
    assert (line["request_id"], line["chunk_ids"]) == ("[removed]", [good[0], "[removed]"])


def test_only_known_fields_are_written() -> None:
    line = _line(_record("app.x", "m", status=200, note="Sara Khan", token="abc"))

    assert line["status"] == 200
    # The name of the field tells the developer what is missing in the list.
    assert line["left_out"] == ["note", "token"]
    assert "Sara" not in json.dumps(line) and "abc" not in json.dumps(line)


def test_numbers_of_tokens_are_not_hidden() -> None:
    line = _line(_record("app.x", "m", input_tokens=1200, output_tokens=80))

    assert (line["input_tokens"], line["output_tokens"]) == (1200, 80)


def test_a_library_gets_no_fields_and_no_values_into_the_log() -> None:
    """Celery puts the text of an error into the message, and again into ``data``."""
    text = "Key (display_name)=(Sara Khan) already exists"
    line = _line(
        _record("celery.x", "Task %(name)s: %(exc)s", {"name": "t", "exc": text}, data={"e": text})
    )

    assert line["message"] == "Task [value]: [value]"
    assert set(line) == {"timestamp", "level", "logger", "message", "env"}
    assert _line(_record("x", "%s in %d tries", "Sara", 3))["message"] == "[value] in 3 tries"
    # Something that does not fit is not a reason to lose the line.
    assert _line(_record("x", "%d", "Sara"))["message"] == "%d"


def test_a_warning_is_only_its_place() -> None:
    text = "/lib/pydantic/main.py:12: UserWarning: got 'Sara Khan'\n  return x"

    assert _line(_record("py.warnings", "%s", text))["message"] == (
        "/lib/pydantic/main.py:12: UserWarning"
    )


def _log_calls() -> Iterator[tuple[str, ast.Call]]:
    levels = {"debug", "info", "warning", "error", "exception", "critical", "log"}
    for path in APP.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr in levels
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id == "logger"
            ):
                yield f"{path.relative_to(APP).as_posix()}:{node.lineno}", node


def test_no_log_line_of_ours_has_data_in_its_message() -> None:
    calls = list(_log_calls())
    assert len(calls) > 50
    for place, call in calls:
        assert len(call.args) == 1 and isinstance(call.args[0], ast.Constant), place


def test_every_field_that_we_log_is_in_the_list() -> None:
    """Otherwise it is missing in the log. Think first: may it hold what a person has written?"""
    known = {"log_fields", "add_log_fields", "failed"}
    for path in APP.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.Call):
                continue
            name = getattr(node.func, "id", getattr(node.func, "attr", ""))
            used: set[str] = set()
            if name in known:
                used = {one.arg for one in node.keywords if one.arg}
            for keyword in node.keywords:
                if keyword.arg == "extra" and isinstance(keyword.value, ast.Dict):
                    names = [getattr(one, "value", None) for one in keyword.value.keys]
                    used = {one for one in names if isinstance(one, str)}
            assert used <= LOG_FIELDS, f"{path.relative_to(APP)}:{node.lineno}"


def test_every_id_of_an_address_is_in_the_list(settings: Settings) -> None:
    def routes(owner: Any) -> Iterator[APIRoute]:
        for route in owner.routes:
            if isinstance(route, APIRoute):
                yield route
            elif hasattr(route, "original_router"):
                yield from routes(route.original_router)

    names = {
        name
        for route in routes(create_app(settings))
        for name in route.param_convertors
        if name.endswith("_id")
    }
    assert "complaint_id" in names

    found = ids_in_path({"path_params": dict.fromkeys(names, str(uuid4()))})
    assert set(found) <= LOG_FIELDS
    # The ID of a question must not replace the one of the request.
    assert "request_id" not in found


def test_an_address_is_no_way_into_the_log() -> None:
    scope: Any = {"path_params": {"complaint_id": "sara@example.com", "file_id": str(uuid4())}}

    assert set(ids_in_path(scope)) == {"file_id"}


# --- Which level, and which texts -----------------------------------------------------------


def test_only_development_shows_the_text_of_an_error() -> None:
    shows = {env: Settings.model_construct(app_env=env).logs_error_texts for env in AppEnv}

    assert [env for env, shown in shows.items() if shown] == [AppEnv.DEVELOPMENT]


@pytest.mark.parametrize("name", ["openai", "httpx", "httpcore", "langsmith", "celery.app.trace"])
def test_debug_never_reaches_libraries_that_log_whole_requests(
    lines: io.StringIO, name: str
) -> None:
    configure_logging(level="DEBUG", env="test", include_exception_messages=True)

    assert not logging.getLogger(name).isEnabledFor(logging.INFO)


def test_crashes_are_lines_of_the_log(lines: io.StringIO) -> None:
    undo = log_crashes()
    try:
        try:
            raise ValueError("Sara Khan")
        except ValueError as error:
            sys.excepthook(type(error), error, error.__traceback__)

        def fail() -> None:
            raise ValueError("Sara Khan")

        thread = threading.Thread(target=fail)
        thread.start()
        thread.join()
        warnings.warn("Sara Khan", UserWarning, stacklevel=1)
    finally:
        undo()

    program, other, warned = _read(lines)
    assert (program["level"], other["level"]) == ("CRITICAL", "CRITICAL")
    assert program["exception"][0]["type"] == other["exception"][0]["type"] == "builtins.ValueError"
    assert warned["logger"] == "py.warnings"
    assert "Sara" not in lines.getvalue()


# --- The line of a request ------------------------------------------------------------------


def _only(output: io.StringIO) -> dict[str, Any]:
    (line,) = [one for one in _read(output) if one["message"] == "request finished"]
    return line


def test_every_refused_request_has_its_code_in_one_line() -> None:
    app = app_for_everybody()
    cases = [
        ("GET", "/api/v1/me", {}, 401, "AUTHENTICATION_REQUIRED", "/api/v1/me"),
        ("GET", "/api/v1/sara@example.com", {}, 404, "NOT_FOUND", "unmatched"),
        ("DELETE", "/api/v1/me", {}, 405, "METHOD_NOT_ALLOWED", None),
        ("POST", "/x", {"content-length": "99999999"}, 413, "PAYLOAD_TOO_LARGE", None),
    ]  # fmt: skip
    client = TestClient(app)
    for method, path, headers, status, code, route in cases:
        output = _capture()
        assert client.request(method, path, headers=headers).status_code == status

        (line,) = _read(output)
        assert (line["status"], line["error_code"]) == (status, code)
        assert route in (None, line["route"])
        assert "sara" not in output.getvalue()


def _capture() -> io.StringIO:
    output = io.StringIO()
    handler: Any = next(h for h in logging.getLogger().handlers if h.get_name() == "fieldops-json")
    handler.setStream(output)
    return output


def test_a_database_that_is_away_is_one_line_and_one_for_each_request(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = app_for_everybody()

    @app.get("/other")
    def other() -> None:
        raise ServiceUnavailableError()

    client = TestClient(app)
    DATABASE.worked()
    output = _capture()
    # Nobody listens at this address.
    app.state.auth.identify_person._directory._session_factory.configure(bind=_nowhere())
    for _ in range(5):
        assert client.get("/api/v1/me", headers=SIGNED_IN).status_code == 503
    client.get("/other")

    found = [one["message"] for one in _read(output)]
    assert found.count("request finished") == 6
    assert found.count("requests get no answer from the database") == 1
    # And no stack for each request.
    assert len(output.getvalue()) < 6 * 700
    DATABASE.worked()


def _nowhere() -> Any:
    from pydantic import SecretStr

    from app.infrastructure.database.engine import build_engine

    return build_engine(
        Settings(database_url=SecretStr("postgresql+psycopg://a:b@127.0.0.1:1/c"), _env_file=None)
    )


def test_nobody_reads_about_the_health_in_the_log(settings: Settings) -> None:
    client = TestClient(create_app(settings))
    output = _capture()

    client.get("/health/live")

    assert output.getvalue() == ""


def test_what_a_dependency_finds_out_reaches_the_line_of_the_request(settings: Settings) -> None:
    """It runs in a thread with a copy of the context."""
    app: FastAPI = create_app(settings)
    person = uuid4()

    @app.get("/who")
    def who() -> str | None:
        add_log_fields(person_id=person, refusal=None)
        return current_request_id()

    client = TestClient(app)
    output = _capture()
    request_id = client.get("/who").json()

    line = _only(output)
    assert (line["person_id"], line["request_id"]) == (str(person), request_id)
    assert "refusal" not in line


def test_fields_belong_to_their_block() -> None:
    add_log_fields(status=1)
    assert current_log_fields() == {}
    with log_fields(request_id="req_1"):
        with log_fields(event_id="e", complaint_id=None):
            add_log_fields(workflow_id="w")
            assert current_log_fields() == {
                "request_id": "req_1", "event_id": "e", "workflow_id": "w"
            }  # fmt: skip
        assert current_log_fields() == {"request_id": "req_1"}


# --- One problem ----------------------------------------------------------------------------


class Clock:
    now = 1000.0

    def __call__(self) -> float:
        return self.now


def test_an_outage_of_an_hour_is_a_few_lines(caplog: pytest.LogCaptureFixture) -> None:
    clock = Clock()
    outage = Outage(logging.getLogger("app.x"), "it is away", "it is back", clock=clock)
    caplog.set_level(logging.INFO)

    outage.worked()
    assert caplog.records == []
    for _ in range(3600):
        outage.failed(ValueError("Sara Khan"))
        clock.now += 1
    outage.worked()
    outage.worked()

    *away, back = caplog.records
    assert [vars(one)["times"] for one in away] == [1, 601, 1201, 1801, 2401, 3001]
    assert {one.getMessage() for one in away} == {"it is away"}
    assert (back.getMessage(), vars(back)["times"], vars(back)["seconds"]) == (
        "it is back", 3600, 3600
    )  # fmt: skip
    assert "Sara" not in str([vars(one) for one in caplog.records])
    # The next one is a new problem.
    outage.failed("again")
    assert vars(caplog.records[-1])["times"] == 1


def test_celery_does_not_write_about_every_try_to_reach_redis() -> None:
    clock = Clock()
    quiet = _NotAgainAndAgain(clock=clock)

    def passes(pattern: str, level: int = logging.ERROR) -> bool:
        record = logging.LogRecord("celery.beat", level, "f", 1, pattern, (), None)
        return quiet.filter(record)

    assert passes("Connection error: %s")
    assert not any(passes("Connection error: %s") for _ in range(100))
    assert passes("Something else") and passes("Starting", logging.INFO)
    assert not passes("Scheduler: Sending due task %s (%s)", logging.INFO)
    assert passes("Starting", logging.INFO)
    clock.now += 601
    assert passes("Connection error: %s")


def test_the_database_server_logs_no_values_either() -> None:
    """Without it, PostgreSQL writes "Key (email)=(...) already exists" into its own log."""
    compose = (APP.parents[1] / "docker-compose.yml").read_text(encoding="utf-8")

    assert "log_error_verbosity=terse" in compose
