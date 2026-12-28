"""Made-up data goes through the whole app, and one complaint is followed in the logs (ADR 0016).

What is caught here is the log of a server: JSON on the standard output, without the texts of
errors. The workers are real Celery tasks, only without a Redis between them.
"""

import contextvars
import inspect
import io
import json
import logging
from collections.abc import Iterator
from dataclasses import dataclass, field, replace
from enum import StrEnum
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.ai.agents.customer import CUSTOMER
from app.ai.ports import ChatModels
from app.ai.services.responder import AgentResponder
from app.application.imports.events import CHECK_EVENT
from app.application.limits import Limited, limit_reached
from app.application.notifications.email_events import EMAIL_EVENT
from app.common.exceptions import ServiceUnavailableError
from app.common.types import ActionSource
from app.config import Settings
from app.domain.organizations.enums import Role
from app.infrastructure.checkpointing.factory import Checkpoints
from app.infrastructure.database.models import (
    AuditEvent,
    Complaint,
    EvidenceItem,
    ImportJob,
    Message,
    OutboxEvent,
)
from app.infrastructure.llm.models import is_unavailable
from app.infrastructure.observability.logging import configure_logging, log_crashes
from app.infrastructure.outbox.dispatcher import OutboxDispatcher
from app.infrastructure.repositories.runs import SqlRunDirectory
from app.infrastructure.runs import RunPool
from app.infrastructure.scanners import FAKE_VIRUS, FakeScanner
from app.workers.celery_app import build_celery
from app.workers.jobs import EVENT_JOBS, Services
from app.workers.publisher import celery_handlers
from app.workers.workflow import WorkflowRuntime
from app.workflows.executor import Waiting
from devtools.fake_model import Call, FakeChatModel
from tests.images import pdf, photo
from tests.integration.signin import FakeClerk, call
from tests.integration.test_agent_runs import NO_LIMITS
from tests.integration.test_conversations import Chats
from tests.integration.test_emails import FakePost, Mail
from tests.integration.test_files import Files
from tests.integration.test_intake import Http, make_intake
from tests.integration.world import World

pytestmark = pytest.mark.integration
Factory = sessionmaker[Session]

# Nobody, and nothing that works. The name has no pattern, so no net can catch it.
NAME = "Zubaida Quastenflosser"
EMAIL = "zubaida.q@private.example"
PHONE = "0300-7654321"
SECRET = "sk_live_madeup1234567890"
EVERYTHING = f"{NAME} {EMAIL} {PHONE} {SECRET}"
PARTS = ("Zubaida", "Quastenflosser", "zubaida", "private.example", "7654321", "madeup1234567890")


@dataclass
class Log:
    output: io.StringIO = field(default_factory=io.StringIO)

    def lines(self) -> list[dict[str, Any]]:
        return [json.loads(line) for line in self.output.getvalue().splitlines()]

    def with_(self, **values: Any) -> list[dict[str, Any]]:
        return [
            line
            for line in self.lines()
            if all(line.get(name) == str(value) for name, value in values.items())
        ]


@pytest.fixture
def log(signed_in_app: FastAPI) -> Iterator[Log]:
    """As on a server. After the app, because making it sets up the log too."""
    configure_logging(level="INFO", env="production", include_exception_messages=False)
    log = Log()
    handler: Any = next(h for h in logging.getLogger().handlers if h.get_name() == "fieldops-json")
    before = handler.setStream(log.output)
    undo = log_crashes()
    yield log
    undo()
    handler.setStream(before)


class Plant:
    """The app, its dispatcher and its workers, in one process."""

    def __init__(self, app: FastAPI, factory: Factory, world: World, settings: Settings) -> None:
        self.post = FakePost()
        self.services = replace(
            Services.build(
                settings, session_factory=factory, email_sender=self.post, provider=FakeClerk()
            ),
            scanner=FakeScanner(),
        )
        runtime = WorkflowRuntime.build(settings, factory)
        self.celery = build_celery(settings, lambda: self.services, lambda: runtime)
        self.celery.send_task = self._run
        self.dispatcher = OutboxDispatcher(
            factory, celery_handlers(self.celery), world.organization_id
        )
        self.mail = Mail(make_intake(factory, world), self.services, self.post)
        self.files = Files(app, self.mail)
        self.http = Http(app, world)
        # The event of the world is not one of a use case.
        with factory.begin() as session:
            session.get_one(OutboxEvent, world.ids[OutboxEvent]).event_type = "WorkStarted"

    def _run(self, name: str, *, args: list[Any], task_id: str, **_: Any) -> None:
        """What a worker does. It gets only the message, and nothing of this process."""
        message = json.loads(json.dumps(args))
        task = self.celery.tasks[name]
        contextvars.Context().run(lambda: task.apply(args=message, task_id=task_id))

    def work(self) -> None:
        while self.dispatcher.run_once().dispatched:
            pass


@pytest.fixture
def plant(
    signed_in_app: FastAPI, session_factory: Factory, org_a: World, db_settings: Settings
) -> Plant:
    return Plant(signed_in_app, session_factory, org_a, db_settings)


def _ok(response: Any) -> Any:
    assert response.status_code in (200, 201, 202), response.text
    return response.json()


# --- No personal data ---------------------------------------------------------------------


def test_made_up_people_and_secrets_are_in_no_log(
    log: Log, plant: Plant, signed_in_app: FastAPI, session_factory: Factory, org_a: World
) -> None:
    app, http, files = signed_in_app, plant.http, plant.files

    # The form, also with mistakes and in places where nobody expects it.
    created = http(
        Role.CUSTOMER,
        "/complaints",
        {"description": EVERYTHING, "symptoms": {"noise": NAME}},
        headers={"Idempotency-Key": f"{uuid4()}", "X-Request-ID": "Zubaida-7654321"},
    )
    complaint_id = UUID(_ok(created)["complaint_id"])
    http(Role.CUSTOMER, "/complaints", {"description": EVERYTHING, EMAIL: NAME})
    http(Role.CUSTOMER, "/complaints", {"description": 5, "asset_id": EMAIL})
    http(Role.CUSTOMER, f"/complaints/{EMAIL}")
    http(Role.CUSTOMER, f"/{NAME}?email={EMAIL}")
    http(Role.ADMIN, f"/admin/members?query={NAME}")
    call(app, EMAIL, "/api/v1/me")

    # A photo and a PDF with their names and descriptions.
    image = _ok(files.to_complaint(complaint_id, name=f"{NAME}.jpg", description=EVERYTHING))
    _ok(files.to_complaint(complaint_id, content=pdf(), name=f"{EMAIL}.pdf"))
    files.to_complaint(complaint_id, content=EVERYTHING.encode(), name=f"{NAME}.exe")
    assert files.content(Role.ADMIN, image["id"]).status_code == 200

    # The chat, with a tool that gets nonsense, and with a model that fails.
    model = FakeChatModel(
        turns=[
            [Call("search_customer_knowledge", json.dumps({"query": EVERYTHING}))],
            [Call("get_complaint_status", json.dumps({NAME: EVERYTHING}))],
            [Call(NAME, "{}")],
            [f"Hello {EVERYTHING}."],
            [RuntimeError(EVERYTHING)],
        ]
    )
    chats = Chats(plant.mail)
    responder = AgentResponder(
        chats.uow,
        SqlRunDirectory(session_factory),
        ChatModels(main=model, is_unavailable=is_unavailable),
        [CUSTOMER],
        NO_LIMITS,
    )
    pool = RunPool(session_factory, responder)
    pool.start()
    app.state.runs = pool
    try:
        for _ in range(2):
            http(
                Role.CUSTOMER,
                f"/conversations/{chats.known_id}/messages",
                {"message": f"I am {EVERYTHING}."},
            )
    finally:
        pool.stop()

    # An import with a good row and a bad one.
    csv = f"code,name\nX1,{NAME}\n{EMAIL} {PHONE},{NAME}\n,\n".encode()
    imported = call(
        app,
        org_a.clerk[Role.ADMIN],
        "/api/v1/admin/imports",
        method="POST",
        data={"type": "skills"},
        files={"file": (f"{NAME}.csv", csv, "text/csv")},
        headers={"Idempotency-Key": str(uuid4())},
    )
    assert imported.status_code < 300, imported.text
    plant.work()

    # Errors that nobody has thought of: in the API, in a task, in the dispatcher.
    @app.get("/boom")
    def boom() -> None:
        with session_factory.begin() as session:
            session.execute(
                text("INSERT INTO users (id, email) VALUES (gen_random_uuid(), :email)"),
                {"email": EVERYTHING},
            )

    TestClient(app).get("/boom")

    def broken(*_: Any) -> None:
        raise ValueError(EVERYTHING)

    class BrokenScanner:
        def scan(self, path: Path) -> None:
            raise ValueError(f"{path} {EVERYTHING}")

    task = plant.celery.tasks[EVENT_JOBS[CHECK_EVENT].name]
    task.apply(args=[{"version": 2, "event_id": EVERYTHING}])
    plant.services = replace(plant.services, scanner=BrokenScanner())
    _ok(files.to_complaint(complaint_id, content=pdf(), name="other.pdf"))
    plant.work()
    plant.dispatcher.handlers = dict.fromkeys(plant.dispatcher.handlers, broken)
    _ok(files.to_complaint(complaint_id, content=pdf(), name="last.pdf"))
    plant.dispatcher.run_once()

    # And libraries that write the text of an error.
    library = logging.getLogger("celery.worker.request")
    library.error("Task handler raised error: %r", ValueError(EVERYTHING), extra={"x": NAME})
    try:
        broken()
    except ValueError:
        logging.getLogger("uvicorn.error").exception("Exception in ASGI application")

    # It has really been there.
    with session_factory() as session:
        assert session.get_one(Complaint, complaint_id).description == EVERYTHING
        assert NAME in session.get_one(EvidenceItem, UUID(image["id"])).original_file_name
        said = session.scalars(
            select(Message.content).where(Message.conversation_id == chats.known_id)
        ).all()
        assert any(NAME in one for one in said)
        assert NAME in session.get_one(ImportJob, UUID(imported.json()["import_id"])).file_name
        requests = session.scalars(
            select(AuditEvent.request_id).where(AuditEvent.organization_id == org_a.organization_id)
        ).all()
        events = session.scalars(
            select(OutboxEvent.correlation_id).where(
                OutboxEvent.organization_id == org_a.organization_id
            )
        ).all()

    written = log.output.getvalue()
    for part in PARTS:
        assert part not in written, [line for line in log.lines() if part in json.dumps(line)][:1]
        assert not [one for one in (*requests, *events) if one and part in one]
    # Every kind of place has written something, so there was something to find.
    messages = {line["message"] for line in log.lines()}
    assert {
        "request finished",
        "unhandled error",
        "file opened",
        "a model was used",
        "an answer failed",
        "outbox event sent on",
        "outbox event was not handled",
        "task finished",
        "task failed",
        "Exception in ASGI application",
    } <= messages
    assert "Task handler raised error: '[value]'" in messages
    assert not [line for line in log.lines() if "left_out" in line]


# --- One complaint ------------------------------------------------------------------------


def test_a_complaint_can_be_followed_from_the_click_to_the_end(
    log: Log, plant: Plant, org_a: World
) -> None:
    http, mail = plant.http, plant.mail
    clicks: list[str] = []

    def click(role: Role, path: str, body: dict[str, Any]) -> Any:
        response = http(role, path, body)
        clicks.append(response.headers["X-Request-ID"])
        answer = _ok(response)
        plant.work()
        return answer

    created = click(
        Role.CUSTOMER, "/complaints", {"asset_id": str(mail.intake.asset_id), "description": "Wet."}
    )
    complaint_id = UUID(created["complaint_id"])

    def decide(address: str = "decision", **body: Any) -> None:
        (waiting,) = _ok(http(Role.ADMIN, f"/complaints/{complaint_id}"))["pending_reviews"]
        review = f"/reviews/{waiting['review_id']}"
        version = _ok(http(Role.ADMIN, review))["version"]
        click(Role.ADMIN, f"{review}/{address}", {**body, "expected_version": version})

    decide(decision="approve")
    decide("assignment-decision", decision="approve", technician_id=str(mail.technician_id))
    job = f"/work-orders/{mail.order(complaint_id).id}"

    def version() -> int:
        return int(_ok(http(Role.TECHNICIAN, job))["version"])

    click(Role.TECHNICIAN, f"{job}/start", {"expected_version": version()})
    report = {"work_performed": ["Cleaned."], "observations": ["Dry."], "outcome": "fixed"}
    click(Role.TECHNICIAN, f"{job}/completion", {**report, "expected_version": version()})
    decide(decision="approve", customer_report={"shown_observations": [0], "file_ids": []})

    # The first click has only its own ID. It leads to the event, the task and the workflow.
    first = log.with_(request_id=clicks[0])
    way = [line["message"] for line in first]
    for message in (
        "request finished",
        "task started",
        "workflow event handled",
        "task finished",
        "outbox event sent on",
    ):
        assert message in way, way
    (request,) = [line for line in first if line["message"] == "request finished"]
    assert request["person_id"] == str(org_a.customer_id)
    assert request["organization_id"] == str(org_a.organization_id)
    run = mail.run(complaint_id)
    (started,) = [line for line in first if line["message"] == "workflow event handled"]
    assert started["workflow_id"] == str(run.id)
    assert started["task_id"] == started["event_id"]
    assert started["complaint_id"] == str(complaint_id)

    # The complaint joins what the three people did, up to the end.
    whole = log.with_(complaint_id=complaint_id)
    assert {line["request_id"] for line in whole} >= set(clicks)
    handled = [line for line in whole if line["message"] == "workflow event handled"]
    assert {line["workflow_id"] for line in handled} == {str(run.id)}
    assert handled[-1]["request_id"] == clicks[-1]
    assert str(run.execution_status) == "completed"

    # No line of a worker is without the click that it goes back to. Emails are among them.
    tasks = [line for line in log.lines() if "task" in line]
    assert {line["task"] for line in tasks} >= {"workflow.run_event", "notifications.send_email"}
    assert {line.get("request_id") for line in tasks} <= set(clicks)


def test_who_opened_a_file_and_who_was_refused(log: Log, plant: Plant, org_a: World) -> None:
    complaint_id = plant.mail.intake.create(confirm_not_duplicate=True).complaint_id
    file_id = _ok(plant.files.to_complaint(complaint_id, content=photo()))["id"]

    for preview in (False, True):
        assert plant.files.content(Role.ADMIN, file_id, preview=preview).status_code == 200
    opened = [line for line in log.lines() if line["message"] == "file opened"]
    assert [(line["person_id"], line["file_id"], line["preview"]) for line in opened] == [
        (str(org_a.admin_id), file_id, False),
        (str(org_a.admin_id), file_id, True),
    ]

    # A technician without the job may not even know that the file is there.
    assert plant.files.content(Role.TECHNICIAN, file_id).status_code == 404
    assert plant.http(Role.CUSTOMER, "/admin/members").status_code == 403
    refused = [line for line in log.lines() if line.get("status") in (403, 404)]
    assert [(line["status"], line["error_code"], line["person_id"]) for line in refused] == [
        (404, "NOT_FOUND", str(org_a.technician_user_id)),
        (403, "PERMISSION_DENIED", str(org_a.customer_id)),
    ]
    assert refused[0]["file_id"] == file_id
    assert len([line for line in log.lines() if line["message"] == "file opened"]) == 2


def test_what_a_worker_causes_goes_back_to_the_same_request(
    plant: Plant, session_factory: Factory, org_a: World
) -> None:
    """A worker has no request of its own: neither for its next event, nor for the audit."""
    complaint_id = plant.mail.intake.create(confirm_not_duplicate=True).complaint_id
    sent = plant.files.to_complaint(complaint_id, content=pdf() + FAKE_VIRUS, name="bad.pdf")
    file_id = UUID(_ok(sent)["id"])
    plant.mail.allow(everybody=True)
    plant.services = replace(
        plant.services, allowed_addresses=plant.mail.services.allowed_addresses
    )
    plant.post.error = ServiceUnavailableError()
    reported = plant.http(
        Role.CUSTOMER,
        "/complaints",
        {"description": "It smells of gas.", "severity": "safety_risk"},
    )
    _ok(reported)
    plant.work()

    with session_factory() as session:
        refused = session.scalars(
            select(AuditEvent.request_id).where(
                AuditEvent.resource_id == file_id, AuditEvent.source == ActionSource.WORKER
            )
        ).all()
        emails = session.execute(
            select(OutboxEvent.correlation_id, OutboxEvent.payload["attempt"].astext).where(
                OutboxEvent.organization_id == org_a.organization_id,
                OutboxEvent.event_type == EMAIL_EVENT,
                OutboxEvent.available_at > func.now(),
            )
        ).all()
    assert refused == [sent.headers["X-Request-ID"]]
    # The first try did not work, and the worker has asked for the second one.
    assert {tuple(one) for one in emails} == {(reported.headers["X-Request-ID"], "2")}


class _Stranger(StrEnum):
    X = "x"


def test_a_checkpoint_gives_back_our_type_and_no_other(db_settings: Settings) -> None:
    """LangGraph takes every type today, with a warning, and none that is not named later."""
    checkpoints = Checkpoints(db_settings)
    serde = checkpoints.saver().serde

    assert type(serde.loads_typed(serde.dumps_typed(Waiting.HUMAN))) is Waiting
    assert not isinstance(serde.loads_typed(serde.dumps_typed(_Stranger.X)), _Stranger)
    checkpoints.close()


class _Full:
    """The person has used up their requests. The first one is still allowed."""

    def __init__(self) -> None:
        self.used = 0

    def take(self, what: Limited, person: object) -> None:
        self.used += 1
        if self.used > 1:
            raise limit_reached(what, retry_after=5)

    def close(self) -> None:
        return None


def test_who_makes_too_many_requests_is_in_the_log(
    log: Log, plant: Plant, signed_in_app: FastAPI, org_a: World
) -> None:
    """The limit is taken before the database is asked, so an earlier request has to know it."""
    signed_in_app.state.limits = _Full()

    assert [plant.http(Role.CUSTOMER, "/me").status_code for _ in range(2)] == [200, 429]

    (line,) = [line for line in log.lines() if line.get("status") == 429]
    assert (line["error_code"], line["person_id"]) == ("RATE_LIMITED", str(org_a.customer_id))


def test_every_way_to_a_file_is_in_the_log(signed_in_app: FastAPI) -> None:
    """Photos and PDFs, and documents. A new way has to write it too."""

    def routes(owner: Any) -> Iterator[APIRoute]:
        for route in owner.routes:
            if isinstance(route, APIRoute):
                yield route
            elif hasattr(route, "original_router"):
                yield from routes(route.original_router)

    downloads = [
        route.endpoint
        for route in routes(signed_in_app)
        if "application/pdf" in route.responses.get(200, {}).get("content", {})
    ]
    assert len(downloads) == 2
    for endpoint in downloads:
        assert '"file opened"' in inspect.getsource(endpoint)
