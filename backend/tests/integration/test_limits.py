"""What one person may do how often (ADR 0016, Part D), with the real Redis.

The other tests have no Redis, and so no limits (``conftest.py``). Every person here is new, so
nothing is left from an earlier run.
"""

import socket
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import replace
from typing import Any
from uuid import UUID, uuid4

import pytest
import uvicorn
from fastapi import FastAPI
from sqlalchemy.orm import Session, sessionmaker

from app.ai.agents.customer import CUSTOMER
from app.ai.agents.technician import TECHNICIAN
from app.ai.context import AnswerContext
from app.application.conversations.actions import Click
from app.application.conversations.send import SendMessage
from app.application.evidence.upload import FileUpload, UploadComplaintFile
from app.application.knowledge.retrieval import SearchRequest, SearchScope
from app.application.limits import Limited
from app.common.exceptions import PossibleDuplicateError, RateLimitedError
from app.config import Settings
from app.domain.complaints.enums import ComplaintStatus
from app.domain.conversations.actions import ActionState
from app.domain.conversations.enums import ConversationScope
from app.domain.knowledge.documents import Audience
from app.domain.organizations.enums import Role
from app.domain.work_orders.enums import CompletionOutcome
from app.infrastructure.database.unit_of_work import unit_of_work_factory
from app.infrastructure.limits import RedisLimits, Rule, rules_of
from app.infrastructure.storage.local import LocalFileStorage
from devtools.fake_model import Call
from tests.images import photo
from tests.integration.signin import error_code
from tests.integration.test_attacks import Everybody
from tests.integration.test_closing import Closing
from tests.integration.test_conversations import Chats
from tests.integration.test_intake import Http, key, make_intake, together
from tests.integration.test_prepared_actions import Prepared
from tests.integration.world import World

pytestmark = pytest.mark.integration
Factory = sessionmaker[Session]
C = ComplaintStatus
REDIS = Settings(_env_file=None).redis_url.get_secret_value()


def make_limits(**most: int) -> RedisLimits:
    """Only these are small. The others stay as they are for real people."""
    rules = dict(rules_of(Settings(_env_file=None)))
    for name, number in most.items():
        what = Limited(name)
        rules[what] = Rule(number, rules[what].seconds)
    return RedisLimits(REDIS, rules)


def refused(result: Any) -> bool:
    return isinstance(result, RateLimitedError)


# --- The counter ----------------------------------------------------------------------------


def test_the_last_one_works_and_the_next_does_not_and_later_it_does() -> None:
    limits = RedisLimits(REDIS, {Limited.NOTES: Rule(3, 1)})
    person = uuid4()
    limits.take(Limited.NOTES, person)
    limits.take(Limited.NOTES, person)
    time.sleep(0.6)
    limits.take(Limited.NOTES, person)
    # What is refused does not count, or somebody who keeps trying would never get in again.
    for _ in range(5):
        with pytest.raises(RateLimitedError) as error:
            limits.take(Limited.NOTES, person)
    assert error.value.details == {"remaining": 0, "retry_after_seconds": 1}
    limits.take(Limited.NOTES, uuid4())  # Somebody else.

    time.sleep(0.5)
    limits.take(Limited.NOTES, person)


def test_the_window_slides() -> None:
    """Not "ten at 11:59 and ten more at 12:00"."""
    limits = RedisLimits(REDIS, {Limited.NOTES: Rule(2, 1)})
    person = uuid4()
    limits.take(Limited.NOTES, person)
    time.sleep(0.6)
    limits.take(Limited.NOTES, person)
    time.sleep(0.5)  # Only the first one is over.
    limits.take(Limited.NOTES, person)
    with pytest.raises(RateLimitedError):
        limits.take(Limited.NOTES, person)


def test_many_at_the_same_moment_cannot_go_around_it() -> None:
    limits = make_limits(complaints=10)
    person = uuid4()
    results = together(*[lambda: limits.take(Limited.COMPLAINTS, person)] * 40)
    assert sum(refused(one) for one in results) == 30


def test_it_goes_away_by_itself() -> None:
    limits = make_limits()
    person = uuid4()
    limits.take(Limited.NOTES, person)
    assert 3590 < limits._client.ttl(f"limit:notes:{person}") <= 3600


# --- What counts ----------------------------------------------------------------------------


@pytest.fixture
def limited(session_factory: Factory, org_a: World) -> Callable[..., Closing]:
    def play(**most: int) -> Closing:
        intake = make_intake(session_factory, org_a)
        intake.uow = unit_of_work_factory(session_factory, make_limits(**most))
        return Closing(intake)

    return play


def test_new_complaints_of_the_form_and_of_the_chat(limited: Callable[..., Closing]) -> None:
    play = limited(complaints=2)
    room = Prepared(play)
    first = key()
    play.intake.create(key=first)
    play.intake.create(key=first)  # The same request again is no second complaint.
    with pytest.raises(PossibleDuplicateError):
        play.intake.create()  # Nothing was created, so nothing counts.

    # Two cards: preparing is free, and the clicks count.
    chats = [room.chat(), room.chat()]
    said = "The tap drips."
    cards = []
    for chat in chats:
        room.say(chat, said, "create_complaint", description=said, not_in_the_list=True)
        cards.append(room.cards(chat)[-1])
    again = key()
    assert room.confirm(chats[0], cards[0], click=Click(), key=again).state is ActionState.DONE
    assert room.confirm(chats[0], cards[0], click=Click(), key=again).state is ActionState.DONE
    before = play.intake.counts()
    with pytest.raises(RateLimitedError) as error:
        room.confirm(chats[1], cards[1], click=Click())
    assert 3500 < int(str(error.value.details["retry_after_seconds"])) <= 3600
    # Nothing is left behind, and the card can be used later.
    assert play.intake.counts() == before
    assert room.cards(chats[1])[-1].state is ActionState.OPEN
    with pytest.raises(RateLimitedError):
        play.intake.create(confirm_not_duplicate=True)


def test_notes_of_the_form_and_of_the_chat(limited: Callable[..., Closing]) -> None:
    play = limited(notes=2)
    room = Prepared(play)
    complaint_id = play.at(C.PENDING_ADMIN_REVIEW)
    same = key()
    play.add_note(complaint_id, key=same)
    play.add_note(complaint_id, key=same)
    chat = room.chat(complaint_id)
    assert "error" not in room.use_note(chat, "It smells.", "It smells.")

    found = room.use_note(chat, "It is loud.", "It is loud.")
    assert found["error"] == "RATE_LIMITED"
    assert "Too many notes in one hour. Try again in" in found["message"]
    with pytest.raises(RateLimitedError):
        play.add_note(complaint_id, "One more.")
    assert len(room.notes(complaint_id)) == 2


def test_cancellations_and_reopenings_count_together(limited: Callable[..., Closing]) -> None:
    play = limited(cancellations=3)
    done, started = play.completed(), play.started()
    open_ones = [play.at(C.PENDING_ADMIN_REVIEW) for _ in range(3)]

    play.reopen(done)
    play.cancel(started)  # Only asks for it, because the work is under way.
    play.cancel(open_ones[0])
    with pytest.raises(RateLimitedError):
        play.cancel(open_ones[1])
    assert play.intake.row(open_ones[1]).status is C.PENDING_ADMIN_REVIEW
    # An admin does their work.
    play.admin_cancel(open_ones[1])


def test_reopening_is_refused_too(limited: Callable[..., Closing]) -> None:
    play = limited(cancellations=1)
    done, waiting = play.completed(), play.finished()
    # "Not fixed" is the answer to our own question, and so it is free.
    play.confirm(waiting, CompletionOutcome.NOT_FIXED, comment="It still leaks.")
    play.cancel(play.at(C.PENDING_ADMIN_REVIEW))
    with pytest.raises(RateLimitedError):
        play.reopen(done)
    assert play.intake.row(done).status is C.COMPLETED


def test_the_card_that_cancels_counts(limited: Callable[..., Closing]) -> None:
    play = limited(cancellations=1)
    room = Prepared(play)
    complaint_id = play.at(C.PENDING_ADMIN_REVIEW)
    chat = room.chat(complaint_id)
    card = room.cancel_it(chat)
    play.cancel(play.at(C.PENDING_ADMIN_REVIEW))
    with pytest.raises(RateLimitedError):
        room.confirm(chat, card)
    assert room.cards(chat)[-1].state is ActionState.OPEN


# --- Searches -------------------------------------------------------------------------------


def test_searches_on_the_page_and_in_the_chat(signed_in_app: FastAPI, org_a: World) -> None:
    limits = make_limits(searches=2)
    knowledge = signed_in_app.state.knowledge
    knowledge._limits = limits
    http = Http(signed_in_app, org_a)
    technician = org_a.person(Role.TECHNICIAN)
    scope = SearchScope(
        organization_id=org_a.organization_id,
        audience=Audience.TECHNICAL,
        asked_by=technician.user_id,
    )
    assert http(Role.TECHNICIAN, "/knowledge/search", {"query": "E7"}).status_code == 200
    knowledge.search(scope, SearchRequest(query="E7"))

    answer = http(Role.TECHNICIAN, "/knowledge/search", {"query": "E7"})
    assert error_code(answer) == (429, "RATE_LIMITED")
    assert "Too many searches in one minute." in answer.json()["error"]["message"]
    with pytest.raises(RateLimitedError):
        knowledge.search(scope, SearchRequest(query="E7"))
    # The investigation searches for nobody.
    knowledge.search(replace(scope, asked_by=None), SearchRequest(query="E7"))


@pytest.mark.parametrize("role", [Role.CUSTOMER, Role.TECHNICIAN])
def test_the_assistants_say_who_searches(
    session_factory: Factory, org_a: World, role: Role, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: list[UUID | None] = []
    play = Closing(make_intake(session_factory, org_a))
    everybody = Everybody(Chats(play))
    original = AnswerContext.__init__

    class Retrieval:
        def search(self, scope: SearchScope, request: SearchRequest) -> Any:
            asked.append(scope.asked_by)
            raise RateLimitedError("Too many searches in one minute. Try again in 30 seconds.")

    def with_retrieval(self: AnswerContext, *args: Any, **values: Any) -> None:
        original(self, *args, **{**values, "knowledge": Retrieval()})

    monkeypatch.setattr(AnswerContext, "__init__", with_retrieval)
    person = play.customer if role is Role.CUSTOMER else play.technician
    tool = "search_customer_knowledge" if role is Role.CUSTOMER else "search_technical_knowledge"
    chat = (
        everybody.chats.open(person, ConversationScope.COMPLAINT).conversation.id
        if role is Role.CUSTOMER
        else everybody.chats.general(person)
    )
    (found,) = everybody.obey(
        chat, person, [Call(tool, '{"query": "E7"}')], agents=[CUSTOMER, TECHNICIAN]
    )
    assert asked == [person.user_id]
    assert found["error"] == "RATE_LIMITED"
    assert "30 seconds" in found["message"]


# --- Requests -------------------------------------------------------------------------------


def test_requests_of_one_person(signed_in_app: FastAPI, org_a: World) -> None:
    signed_in_app.state.limits = make_limits(requests=3)
    http = Http(signed_in_app, org_a)
    # Also /me, and what is refused for another reason.
    assert http(Role.CUSTOMER, "/me").status_code == 200
    assert http(Role.CUSTOMER, "/complaints").status_code == 200
    assert http(Role.CUSTOMER, "/admin/members").status_code == 403

    for path in ("/me", "/complaints"):
        answer = http(Role.CUSTOMER, path, headers={"Origin": "http://localhost:5173"})
        assert error_code(answer) == (429, "RATE_LIMITED")
        seconds = answer.json()["error"]["details"]["retry_after_seconds"]
        assert 50 < seconds <= 60
        assert answer.headers["Retry-After"] == str(seconds)
        # Without this, the web app on another address could not read it.
        assert "Retry-After" in answer.headers["Access-Control-Expose-Headers"]
    # Others, and the check of the server, have nothing to do with it.
    assert http(Role.ADMIN, "/me").status_code == 200
    assert http(Role.CUSTOMER, "/../../health/live").status_code == 200


def test_an_upload_counts_once(signed_in_app: FastAPI, org_a: World) -> None:
    """The route looks who it is before it reads the file, and the framework asks again."""
    signed_in_app.state.limits = make_limits(requests=2)
    http = Http(signed_in_app, org_a)
    for expected in (422, 422, 429):
        answer = http(Role.CUSTOMER, f"/complaints/{uuid4()}/files", {})
        assert answer.status_code == expected


def test_without_redis_the_app_works(signed_in_app: FastAPI, org_a: World) -> None:
    """The address of the tests leads to nobody."""
    http = Http(signed_in_app, org_a)
    assert all(http(Role.CUSTOMER, "/me").status_code == 200 for _ in range(5))


@pytest.fixture
def address(signed_in_app: FastAPI) -> Iterator[tuple[str, int]]:
    """A real server, because the test client always sends the whole body first."""
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port: int = free.getsockname()[1]
    server = uvicorn.Server(
        uvicorn.Config(signed_in_app, host="127.0.0.1", port=port, log_level="warning")
    )
    thread = threading.Thread(target=server.run)
    thread.start()
    while not server.started:
        time.sleep(0.01)
    yield "127.0.0.1", port
    server.should_exit = True
    thread.join()


@pytest.mark.parametrize(
    "path",
    [
        f"/complaints/{uuid4()}/files",
        f"/work-orders/{uuid4()}/files",
        "/admin/imports",
        "/knowledge/documents",
    ],
)
def test_nobody_uploads_without_a_sign_in(address: tuple[str, int], path: str) -> None:
    """The answer comes although the file has not arrived, so it is not on the disk either."""
    with socket.create_connection(address, timeout=5) as connection:
        connection.sendall(
            f"POST /api/v1{path} HTTP/1.1\r\nHost: test\r\nContent-Length: 4000000\r\n"
            "Content-Type: multipart/form-data; boundary=x\r\n\r\n--x\r\n".encode()
        )
        assert connection.recv(100).startswith(b"HTTP/1.1 401")


# --- The older limits, in the database ------------------------------------------------------


def test_two_chats_at_the_same_moment(session_factory: Factory, org_a: World) -> None:
    room = Prepared(Closing(make_intake(session_factory, org_a)))
    chats = [room.chat() for _ in range(6)]
    send = SendMessage(room.uow, room.line, per_hour=2)
    results = together(
        *[
            lambda chat=chat: send.execute(room.customer, chat, "Hi", idempotency_key=key())
            for chat in chats
        ]
    )
    assert sum(refused(one) for one in results) == 4
    (error, *_) = [one for one in results if refused(one)]
    assert 3500 < error.details["retry_after_seconds"] <= 3600


def test_two_files_at_the_same_moment(
    session_factory: Factory, org_a: World, tmp_path: Any
) -> None:
    play = Closing(make_intake(session_factory, org_a))
    complaints = [play.at(C.PENDING_ADMIN_REVIEW) for _ in range(6)]
    upload = UploadComplaintFile(play.uow, LocalFileStorage(tmp_path), per_hour=2)
    file = FileUpload(name="a.jpg", content=photo(), description=None, draft=False)
    results = together(
        *[
            lambda one=one: upload.execute(play.customer, one, file, idempotency_key=key())
            for one in complaints
        ]
    )
    assert sum(refused(one) for one in results) == 4
