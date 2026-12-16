"""The stream of an answer over HTTP, also when the connection breaks (Doc 09 §8.4, §9)."""

import json
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any
from uuid import UUID

import httpx2
import pytest
import uvicorn
from fastapi import FastAPI
from sqlalchemy.orm import Session, sessionmaker

from app.api.v1.conversations.stream import PAYLOADS
from app.domain.conversations.enums import RunEventType
from app.domain.organizations.enums import Role
from app.infrastructure.database.models import AgentRun
from app.infrastructure.runs import RunPool
from devtools.scripted_responder import ScriptedResponder, tool
from tests.clerk import claims, sign
from tests.integration.signin import KEY, call, error_code
from tests.integration.test_endpoints import _as, _second_customer
from tests.integration.test_intake import Http, key
from tests.integration.test_runs import PATIENCE_S, wait_for
from tests.integration.world import World

pytestmark = pytest.mark.integration
Factory = sessionmaker[Session]


@dataclass
class Received:
    """One event, as a browser reads it."""

    id: int
    name: str
    data: dict[str, Any]


def parse(text: str) -> list[Received]:
    """Strict on purpose: only the form that Doc 09 §9 describes."""
    found = []
    assert text == "" or text.endswith("\n\n")
    for block in text.split("\n\n")[:-1]:
        if block.startswith(":"):
            continue
        event, data, number = block.split("\n")
        assert (event[:7], data[:6], number[:4]) == ("event: ", "data: ", "id: ")
        found.append(Received(int(number[4:]), event[7:], json.loads(data[6:])))
    return found


def spoken(events: list[Received]) -> str:
    return "".join(one.data["delta"] for one in events if one.name == "text_delta")


@pytest.fixture
def responder() -> ScriptedResponder:
    return ScriptedResponder()


@pytest.fixture
def http(signed_in_app: FastAPI, org_a: World, responder: ScriptedResponder) -> Http:
    signed_in_app.state.runs = RunPool(signed_in_app.state.session_factory, responder)
    return Http(signed_in_app, org_a)


def _open(http: Http) -> str:
    opened = http(Role.ADMIN, "/conversations", {"scope": "general"}).json()
    return f"/conversations/{opened['conversation_id']}"


# --- A whole answer -------------------------------------------------------------------------


def test_sending_streams_the_answer(http: Http, responder: ScriptedResponder) -> None:
    responder.script = ("One\n\nevent: fake", *tool("list_complaints"), " “two”")
    path = _open(http)
    same = key()

    response = http(Role.ADMIN, f"{path}/messages", {"message": "Hello"}, key=same)

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.headers["cache-control"] == "no-cache"
    events = parse(response.text)
    assert [one.id for one in events] == list(range(1, len(events) + 1))
    assert [one.name for one in events if one.name != "text_delta"] == [
        "message_started",
        "tool_call_started",
        "tool_result",
        "message_completed",
    ]
    for one in events:
        PAYLOADS[RunEventType(one.name)].model_validate(one.data)

    question, answer = http(Role.ADMIN, f"{path}/messages").json()["items"]
    started = events[0].data
    assert question["message_id"] == started["user_message_id"]
    assert (question["run_id"], question["outcome"], question["tool_calls"]) == (None, None, [])
    assert (answer["message_id"], answer["run_id"]) == (started["message_id"], started["run_id"])
    assert answer["content"] == spoken(events) == "One\n\nevent: fake “two”"
    assert answer["outcome"] == "completed"
    assert [one["tool_name"] for one in answer["tool_calls"]] == ["list_complaints"]

    shown = http(Role.ADMIN, path).json()
    assert shown["title"] == "Hello"
    newest = shown["newest_run"]
    assert (newest["status"], newest["allowed_actions"]) == ("completed", [])
    # The same request again gets the same stream, and no second message.
    again = http(Role.ADMIN, f"{path}/messages", {"message": "Hello"}, key=same)
    assert again.text == response.text
    assert len(http(Role.ADMIN, f"{path}/messages").json()["items"]) == 2
    # From any position, also after the end.
    events_path = f"{path}/runs/{started['run_id']}/events"
    for after in (0, 2, len(events), 1000):
        rest = http(Role.ADMIN, events_path, headers={"Last-Event-ID": str(after)})
        assert [one.id for one in parse(rest.text)] == list(range(after + 1, len(events) + 1))


def test_trying_again_over_http(http: Http, responder: ScriptedResponder) -> None:
    responder.script = ("Half", RuntimeError("secret"))
    path = _open(http)
    failed = http(Role.ADMIN, f"{path}/messages", {"message": "Hello"})
    assert failed.status_code == 200
    assert "secret" not in failed.text
    *_, last = parse(failed.text)
    assert (last.name, last.data["code"]) == ("stream_error", "ANSWER_FAILED")
    run = http(Role.ADMIN, path).json()["newest_run"]
    assert (run["status"], run["error_code"]) == ("failed", "ANSWER_FAILED")
    assert run["allowed_actions"] == ["retry"]

    responder.script = ("Whole",)
    retry = f"{path}/runs/{run['run_id']}/retry"
    same = key()
    again, repeated = (http(Role.ADMIN, retry, {}, key=same) for _ in range(2))

    events = parse(again.text)
    assert repeated.text == again.text
    assert events[0].data["user_message_id"] == run["user_message_id"]
    assert (spoken(events), events[-1].name) == ("Whole", "message_completed")
    assert error_code(http(Role.ADMIN, retry, {})) == (409, "RUN_NOT_RETRYABLE")
    newest = events[0].data["run_id"]
    late = http(Role.ADMIN, f"{path}/runs/{newest}/cancel", {})
    assert (late.status_code, late.json()["newest_run"]["status"]) == (200, "completed")


def test_wrong_requests_get_a_normal_error(
    http: Http, session_factory: Factory, org_b: World
) -> None:
    path = _open(http)
    sent = http(Role.ADMIN, f"{path}/messages", {"message": "Hello"})
    run_id = parse(sent.text)[0].data["run_id"]
    send, run = f"{path}/messages", f"{path}/runs/{run_id}"
    bodies: list[dict[str, Any]] = [
        {},
        {"message": None},
        {"message": " "},
        {"message": "x" * 4001},
    ]
    for body in bodies:
        assert error_code(http(Role.ADMIN, send, body)) == (422, "VALIDATION_FAILED"), body
    for extra in ("client_message_id", "role", "organization_id", "run_id"):
        assert http(Role.ADMIN, send, {"message": "Hi", extra: "x"}).status_code == 400, extra
    for post in (send, f"{run}/cancel", f"{run}/retry"):
        without_key = http(Role.ADMIN, post, {"message": "Hi"}, headers={})
        assert without_key.status_code == 422, post
    for wrong in ("-1", "x", str(2**40)):
        refused = http(Role.ADMIN, f"{run}/events", headers={"Last-Event-ID": wrong})
        assert refused.status_code == 422, wrong

    stranger, _ = _second_customer(session_factory, http.world)
    for person, role in (
        (http, Role.TECHNICIAN),
        (http, Role.CUSTOMER),
        (_as(http, Role.CUSTOMER, stranger), Role.CUSTOMER),
        (Http(http.app, org_b), Role.ADMIN),
    ):
        for response in (
            person(role, send, {"message": "Hi"}),
            person(role, f"{run}/events"),
            person(role, f"{run}/cancel", {}),
            person(role, f"{run}/retry", {}),
        ):
            assert error_code(response) == (404, "NOT_FOUND")


def test_the_hourly_limit_over_http(http: Http) -> None:
    http.app.state.settings = http.app.state.settings.model_copy(update={"messages_per_hour": 1})
    path = _open(http)
    assert http(Role.ADMIN, f"{path}/messages", {"message": "1"}).status_code == 200
    refused = http(Role.ADMIN, f"{path}/messages", {"message": "2"})
    assert error_code(refused) == (429, "RATE_LIMITED")


def test_the_app_knows_whether_somebody_answers(signed_in_app: FastAPI, org_a: World) -> None:
    """By default nobody does."""
    http = Http(signed_in_app, org_a)
    assert call(signed_in_app, org_a.clerk[Role.ADMIN]).json()["chat_areas"] == []
    refused = http(Role.ADMIN, f"{_open(http)}/messages", {"message": "Hi"})
    assert error_code(refused) == (503, "CHAT_UNAVAILABLE")

    factory = signed_in_app.state.session_factory
    signed_in_app.state.runs = RunPool(factory, ScriptedResponder())
    # Only for the roles that the person has.
    assert call(signed_in_app, org_a.clerk[Role.ADMIN]).json()["chat_areas"] == ["admin"]


def test_only_some_roles_get_an_answer(signed_in_app: FastAPI, org_a: World) -> None:
    http = Http(signed_in_app, org_a)
    for_customers = ScriptedResponder(roles=frozenset({Role.CUSTOMER}))
    signed_in_app.state.runs = RunPool(signed_in_app.state.session_factory, for_customers)

    assert call(signed_in_app, org_a.clerk[Role.ADMIN]).json()["chat_areas"] == []
    assert call(signed_in_app, org_a.clerk[Role.CUSTOMER]).json()["chat_areas"] == ["customer"]
    refused = http(Role.ADMIN, f"{_open(http)}/messages", {"message": "Hi"})
    assert error_code(refused) == (503, "CHAT_UNAVAILABLE")


# --- A real connection ----------------------------------------------------------------------


@contextmanager
def _served(app: FastAPI) -> Iterator[str]:
    """The test client reads an answer only as a whole. This is a real server."""
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_config=None))
    thread = threading.Thread(target=server.run)
    thread.start()
    try:
        wait_for(lambda: server.started, "the server")
        port = server.servers[0].sockets[0].getsockname()[1]
        yield f"http://127.0.0.1:{port}/api/v1"
    finally:
        server.should_exit = True
        thread.join()


def _take(lines: Iterator[str], enough: Callable[[Received], bool]) -> list[Received]:
    """Reads until an event is enough, or to the end."""
    found: list[Received] = []
    block: list[str] = []
    for line in lines:
        if line:
            block.append(line)
            continue
        arrived = parse("\n".join(block) + "\n\n")
        block = []
        found += arrived
        if arrived and enough(arrived[-1]):
            break
    return found


def _to_the_end(_: Received) -> bool:
    return False


@dataclass
class Browser:
    client: httpx2.Client
    url: str
    token: str

    def headers(self, **more: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}", "Idempotency-Key": key(), **more}

    def get(self, path: str) -> Any:
        return self.client.get(f"{self.url}{path}", headers=self.headers())

    def post(self, path: str, body: dict[str, Any] | None = None) -> Any:
        return self.client.post(f"{self.url}{path}", json=body, headers=self.headers())

    def stream(self, method: str, path: str, **options: Any) -> Any:
        headers = self.headers(**options.pop("more", {}))
        return self.client.stream(method, f"{self.url}{path}", headers=headers, **options)


@contextmanager
def _browser(http: Http) -> Iterator[Browser]:
    token = sign(KEY, claims(http.world.clerk[Role.ADMIN]))
    with _served(http.app) as url, httpx2.Client(timeout=PATIENCE_S) as client:
        yield Browser(client, url, token)


def test_a_broken_connection_loses_and_doubles_nothing(
    http: Http, responder: ScriptedResponder, session_factory: Factory
) -> None:
    gone, tabs_are_there = threading.Event(), threading.Event()
    words = [f"word{number} " for number in range(30)]
    responder.script = (
        *words[:10],
        lambda: gone.wait(PATIENCE_S),
        *words[10:20],
        *tool("list_complaints"),  # Everything before it is saved.
        lambda: tabs_are_there.wait(PATIENCE_S),
        *words[20:],
    )

    def event_count(run_id: str) -> int:
        with session_factory() as session:
            return session.get_one(AgentRun, UUID(run_id)).event_count

    path = _open(http)
    with _browser(http) as browser:
        with browser.stream("POST", f"{path}/messages", json={"message": "Go"}) as response:
            assert response.status_code == 200
            before = _take(response.iter_lines(), lambda one: one.name == "text_delta")
        # The browser is gone. The answer goes on without it.
        gone.set()
        run_id, seen = before[0].data["run_id"], before[-1].id
        wait_for(lambda: event_count(run_id) >= seen + 3, "more text")
        shown = browser.get(path).json()["newest_run"]
        assert (shown["run_id"], shown["status"]) == (run_id, "running")

        # Two tabs: one continues, one starts from the beginning.
        results: dict[int, list[Received]] = {}

        def tab(after: int) -> None:
            more = {"Last-Event-ID": str(after)}
            with browser.stream("GET", f"{path}/runs/{run_id}/events", more=more) as response:
                results[after] = _take(response.iter_lines(), _to_the_end)

        tabs = [threading.Thread(target=tab, args=(after,)) for after in (seen, 0)]
        for one in tabs:
            one.start()
        tabs_are_there.set()
        for one in tabs:
            one.join(PATIENCE_S)
        history = browser.get(f"{path}/messages").json()["items"]

    whole = results[0]
    assert before + results[seen] == whole
    assert [one.id for one in whole] == list(range(1, len(whole) + 1))
    assert spoken(whole) == "".join(words) == history[-1]["content"]
    assert whole[-1].name == "message_completed"


def test_stopping_over_a_real_connection(http: Http, responder: ScriptedResponder) -> None:
    go_on = threading.Event()
    responder.script = ("Some text", lambda: go_on.wait(PATIENCE_S), " more")
    path = _open(http)
    try:
        with (
            _browser(http) as browser,
            browser.stream("POST", f"{path}/messages", json={"message": "Go"}) as response,
        ):
            lines = response.iter_lines()
            before = _take(lines, lambda one: one.name == "text_delta")
            run_id = before[0].data["run_id"]
            busy = browser.post(f"{path}/messages", {"message": "Again"})
            stopped = browser.post(f"{path}/runs/{run_id}/cancel")
            after = _take(lines, _to_the_end)
    finally:
        go_on.set()
    wait_for(lambda: responder.closed == 1, "the thread")

    assert error_code(busy) == (409, "RUN_IN_PROGRESS")
    assert busy.json()["error"]["details"]["run_id"] == run_id
    assert stopped.status_code == 200
    newest = stopped.json()["newest_run"]
    assert (newest["status"], newest["allowed_actions"]) == ("cancelled", ["retry"])
    assert [(one.name, one.data["finish_reason"]) for one in after] == [
        ("message_completed", "cancelled")
    ]
