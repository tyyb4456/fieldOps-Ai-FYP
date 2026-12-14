"""Saved events reach their handlers, also when copies run together or die."""

import threading
from collections import Counter
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy.orm import Session, sessionmaker

from app.commands.__main__ import run
from app.common.exceptions import NotFoundError, PostponedError
from app.common.types import OutboxStatus
from app.config import Settings
from app.infrastructure.database.models import OutboxEvent
from app.infrastructure.database.unit_of_work import SqlUnitOfWork
from app.infrastructure.outbox.dispatcher import (
    CLAIM_TIME,
    LONGEST_RETRY,
    MAX_ATTEMPTS,
    OutboxDispatcher,
    SavedEvent,
)
from tests.integration.world import World

pytestmark = pytest.mark.integration
Factory = sessionmaker[Session]


@dataclass
class Events:
    """Events of a type that only this test uses, so other tests do not disturb it."""

    session_factory: Factory
    world: World
    event_type: str = field(default_factory=lambda: f"Test{uuid4().hex}")
    seen: list[UUID] = field(default_factory=list)

    def add(self, count: int = 1, payload: dict[str, str] | None = None) -> list[UUID]:
        with SqlUnitOfWork(self.session_factory, self.world.actor()) as uow:
            ids = [
                uow.outbox.add(
                    event_type=self.event_type,
                    aggregate_type="test",
                    aggregate_id=uuid4(),
                    payload=payload or {},
                )
                for _ in range(count)
            ]
            uow.commit()
        return ids

    def dispatcher(self, handler: Callable[[SavedEvent], None] | None = None) -> OutboxDispatcher:
        return OutboxDispatcher(
            self.session_factory,
            {self.event_type: handler or (lambda event: self.seen.append(event.id))},
        )

    def let_time_pass(self, event_id: UUID, time: timedelta) -> None:
        with self.session_factory.begin() as session:
            row = session.get_one(OutboxEvent, event_id)
            row.available_at -= time
            if row.claimed_until is not None:
                row.claimed_until -= time

    def row(self, event_id: UUID) -> OutboxEvent:
        with self.session_factory() as session:
            return session.get_one(OutboxEvent, event_id)


@pytest.fixture
def events(session_factory: Factory, org_a: World) -> Events:
    return Events(session_factory, org_a)


def test_an_event_is_handled_once_with_its_organization(events: Events) -> None:
    (event_id,) = events.add(payload={"complaint_id": "c1"})
    received: list[SavedEvent] = []
    dispatcher = events.dispatcher(received.append)

    assert dispatcher.run_once().dispatched == 1
    assert dispatcher.run_once().dispatched == 0

    (event,) = received
    assert (event.id, event.organization_id) == (event_id, events.world.organization_id)
    assert event.payload == {"complaint_id": "c1"}
    row = events.row(event_id)
    assert (row.status, row.attempt_count, row.claimed_by) == (OutboxStatus.DISPATCHED, 1, None)


def test_the_oldest_event_comes_first(events: Events) -> None:
    ids = [events.add()[0] for _ in range(3)]

    events.dispatcher().run_once()

    assert events.seen == ids


def test_an_event_without_a_handler_is_not_lost(events: Events) -> None:
    (event_id,) = events.add()
    nobody = OutboxDispatcher(events.session_factory, {})

    assert nobody.run_once().dispatched == 0
    assert nobody.waiting_without_handler() >= 1
    assert (events.row(event_id).status, events.row(event_id).attempt_count) == (
        OutboxStatus.PENDING,
        0,
    )
    assert events.dispatcher().run_once().dispatched == 1


def test_copies_that_run_together_share_the_work(events: Events) -> None:
    ids = events.add(30)
    start = threading.Barrier(4)

    def copy(_: int) -> int:
        dispatcher = events.dispatcher()
        start.wait()
        return dispatcher.run_once().dispatched

    with ThreadPoolExecutor(4) as pool:
        assert sum(pool.map(copy, range(4))) == 30

    assert Counter(events.seen) == Counter(ids)


def test_a_copy_that_dies_is_replaced_after_its_claim_ends(events: Events) -> None:
    (event_id,) = events.add()

    def die(_: SavedEvent) -> None:
        raise KeyboardInterrupt  # Not an Exception: nothing is cleaned up.

    with pytest.raises(KeyboardInterrupt):
        events.dispatcher(die).run_once()
    assert events.row(event_id).claimed_by is not None

    assert events.dispatcher().run_once().dispatched == 0  # Still claimed.
    events.let_time_pass(event_id, CLAIM_TIME)
    assert events.dispatcher().run_once().dispatched == 1
    assert events.seen == [event_id]


def test_a_slow_copy_does_not_mark_an_event_that_another_one_took(events: Events) -> None:
    """The event is handled twice here. That is why every handler must allow it."""
    (event_id,) = events.add()

    def slow(event: SavedEvent) -> None:
        events.seen.append(event.id)
        events.let_time_pass(event_id, CLAIM_TIME)

        def fails(_: SavedEvent) -> None:
            events.seen.append(event.id)
            raise NotFoundError()

        assert events.dispatcher(fails).run_once().to_retry == 1

    events.dispatcher(slow).run_once()

    assert events.seen == [event_id, event_id]
    row = events.row(event_id)
    # The second copy's answer counts: the event will be tried again.
    assert (row.status, row.last_error) == (OutboxStatus.PENDING, "NOT_FOUND")


def test_a_failing_event_is_tried_later_and_then_given_up(events: Events) -> None:
    bad, good = events.add(2)

    def handler(event: SavedEvent) -> None:
        if event.id == bad:
            raise ValueError("Sara Khan, 12 Main Street")

    counts = events.dispatcher(handler).run_once()

    assert (counts.to_retry, counts.dispatched) == (1, 1)
    assert events.row(good).status is OutboxStatus.DISPATCHED
    # Only the kind of error is stored. The text could hold customer data.
    assert events.row(bad).last_error == "ValueError"
    assert events.dispatcher(handler).run_once().to_retry == 0  # Not yet.
    for _ in range(MAX_ATTEMPTS - 1):
        events.let_time_pass(bad, LONGEST_RETRY)
        events.dispatcher(handler).run_once()
    row = events.row(bad)
    assert (row.status, row.attempt_count) == (OutboxStatus.FAILED, MAX_ATTEMPTS)


def test_the_command_runs_once(
    events: Events, db_settings: Settings, capsys: pytest.CaptureFixture[str]
) -> None:
    (event_id,) = events.add()

    assert run(["dispatch-outbox"], settings=db_settings) == 0

    assert "waiting without a handler" in capsys.readouterr().out
    assert events.row(event_id).status is OutboxStatus.PENDING


def test_an_event_is_never_given_up_while_the_broker_is_away(events: Events) -> None:
    ids = events.add(3)

    def no_broker(_: SavedEvent) -> None:
        raise PostponedError(timedelta(seconds=15))

    dispatcher = events.dispatcher(no_broker)
    for _ in range(MAX_ATTEMPTS * 3):
        counts = dispatcher.run_once()
        # One try is enough to know. The others are not even claimed.
        assert (counts.postponed, counts.failed, counts.to_retry) == (1, 0, 0)
        for event_id in ids:
            events.let_time_pass(event_id, timedelta(seconds=15))

    assert {events.row(event_id).attempt_count for event_id in ids} == {0}
    assert events.dispatcher().run_once().dispatched == 3


def test_an_event_with_a_delay_waits(events: Events) -> None:
    with SqlUnitOfWork(events.session_factory, events.world.actor()) as uow:
        event_id = uow.outbox.add(
            event_type=events.event_type,
            aggregate_type="test",
            aggregate_id=uuid4(),
            payload={},
            delay=timedelta(minutes=5),
        )
        uow.commit()

    assert events.dispatcher().run_once().dispatched == 0
    events.let_time_pass(event_id, timedelta(minutes=5))
    assert events.dispatcher().run_once().dispatched == 1
