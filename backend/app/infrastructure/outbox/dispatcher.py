"""Gives saved events to their handlers, at least once (Doc 08 §6, ADR 0006).

Several copies may run. A copy claims one event for a short time, commits, runs the handler
outside that transaction, and then marks the event. If it dies in between, the claim expires
and another copy takes the event, so **a handler can see an event twice** and must not do its
work a second time.

Only the database's clock is used. The clocks of two machines never agree exactly.

A handler that cannot even try, because the message broker is down, raises ``PostponedError``.
That is not a failure of the event, so it never uses up its attempts, however long it takes.

Events without a handler stay where they are. They are not lost when the part that needs them
is built later.
"""

import logging
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass, field
from datetime import timedelta
from uuid import UUID, uuid4

from sqlalchemy import ColumnElement, func, or_, select, update
from sqlalchemy.orm import Session, sessionmaker

from app.common.exceptions import AppError, PostponedError
from app.common.types import OutboxStatus
from app.infrastructure.database.base import JsonObject
from app.infrastructure.database.models import OutboxEvent
from app.infrastructure.execution.failures import add_task_failure
from app.infrastructure.execution.retries import jittered
from app.infrastructure.observability.context import log_fields
from app.infrastructure.observability.outages import Outage

logger = logging.getLogger(__name__)
_BROKER = Outage(logger, "events wait, because Redis cannot be reached", "events are sent again")

MAX_ATTEMPTS = 8
# In ``task_failures``.
DISPATCH_TASK = "outbox.dispatch"
CLAIM_TIME = timedelta(minutes=1)
FIRST_RETRY = timedelta(seconds=5)
LONGEST_RETRY = timedelta(minutes=10)


@dataclass(frozen=True, slots=True, kw_only=True)
class SavedEvent:
    """The payload holds IDs. A handler loads the records and checks that the event still fits."""

    id: UUID
    organization_id: UUID
    event_type: str
    aggregate_id: UUID
    payload: JsonObject
    correlation_id: str | None


EventHandler = Callable[[SavedEvent], None]


@dataclass(slots=True)
class DispatchCounts:
    dispatched: int = 0
    to_retry: int = 0
    failed: int = 0
    postponed: int = 0


@dataclass(frozen=True, slots=True)
class _Claim:
    event: SavedEvent
    attempt: int


@dataclass(slots=True)
class OutboxDispatcher:
    session_factory: sessionmaker[Session]
    handlers: Mapping[str, EventHandler]
    # Only the events of this organization. None: all of them.
    organization_id: UUID | None = None
    # Who holds a claim. A copy that lost its claim must not mark the event.
    name: str = field(default_factory=lambda: f"dispatcher-{uuid4().hex[:12]}")

    def run_once(self, *, limit: int = 100) -> DispatchCounts:
        """Handles what is due now, oldest first, up to ``limit`` events."""
        counts = DispatchCounts()
        # One event of a type was postponed, so the others of this type would be too. They are
        # left alone in this run, so events of other types do not wait for them.
        paused: set[str] = set()
        for _ in range(limit):
            claim = self._claim(paused)
            if claim is None:
                break
            if self._handle(claim, counts):
                paused.add(claim.event.event_type)
        return counts

    def waiting(self) -> int:
        """Events with a handler that are not done, also the ones another copy has claimed."""
        with self.session_factory() as session:
            return (
                session.scalar(
                    select(func.count())
                    .select_from(OutboxEvent)
                    .where(
                        OutboxEvent.status == OutboxStatus.PENDING,
                        OutboxEvent.event_type.in_(list(self.handlers)),
                        *self._scope(),
                    )
                )
                or 0
            )

    def _scope(self) -> tuple[ColumnElement[bool], ...]:
        if self.organization_id is None:
            return ()
        return (OutboxEvent.organization_id == self.organization_id,)

    def waiting_without_handler(self) -> int:
        with self.session_factory() as session:
            return (
                session.scalar(
                    select(func.count())
                    .select_from(OutboxEvent)
                    .where(
                        OutboxEvent.status == OutboxStatus.PENDING,
                        OutboxEvent.event_type.not_in(list(self.handlers)),
                    )
                )
                or 0
            )

    def _claim(self, paused: Collection[str]) -> _Claim | None:
        # The start of this transaction.
        now = func.now()
        with self.session_factory.begin() as session:
            row = session.scalars(
                select(OutboxEvent)
                .where(
                    OutboxEvent.status == OutboxStatus.PENDING,
                    OutboxEvent.event_type.in_([t for t in self.handlers if t not in paused]),
                    OutboxEvent.available_at <= now,
                    or_(OutboxEvent.claimed_until.is_(None), OutboxEvent.claimed_until < now),
                    *self._scope(),
                )
                .order_by(OutboxEvent.available_at, OutboxEvent.created_at)
                .limit(1)
                # Another copy that is claiming at this moment is passed by, not waited for.
                .with_for_update(skip_locked=True)
            ).one_or_none()
            if row is None:
                return None
            row.claimed_by = self.name
            row.claimed_until = now + CLAIM_TIME
            # Counted here, so an event that kills the process also ends as failed.
            row.attempt_count += 1
            return _Claim(
                SavedEvent(
                    id=row.id,
                    organization_id=row.organization_id,
                    event_type=row.event_type,
                    aggregate_id=row.aggregate_id,
                    payload=row.payload,
                    correlation_id=row.correlation_id,
                ),
                row.attempt_count,
            )

    def _handle(self, claim: _Claim, counts: DispatchCounts) -> bool:
        """True when it was postponed."""
        event = claim.event
        with log_fields(
            event_id=event.id,
            event_type=event.event_type,
            record_id=event.aggregate_id,
            organization_id=event.organization_id,
            complaint_id=event.payload.get("complaint_id"),
            # Of the request that saved the event.
            request_id=event.correlation_id,
        ):
            return self._give(claim, counts)

    def _give(self, claim: _Claim, counts: DispatchCounts) -> bool:
        event = claim.event
        if claim.attempt > MAX_ATTEMPTS:
            self._finish(event, status=OutboxStatus.FAILED)
            counts.failed += 1
            return False
        try:
            self.handlers[event.event_type](event)
        except PostponedError as error:
            # One problem, and not one for each event that waits.
            _BROKER.failed(error.code)
            self._finish(
                event,
                attempt_count=OutboxEvent.attempt_count - 1,
                last_error=error.code,
                available_at=func.now() + error.wait,
            )
            counts.postponed += 1
            return True
        except Exception as error:  # One bad event must not stop the others.
            # Only the kind of error: a message could contain customer data.
            reason = error.code if isinstance(error, AppError) else type(error).__name__
            logger.warning(
                "outbox event was not handled",
                extra={"attempt": claim.attempt, "error": reason},
            )
            if claim.attempt >= MAX_ATTEMPTS:
                self._finish(event, status=OutboxStatus.FAILED, last_error=reason)
                counts.failed += 1
            else:
                # Random, so events that failed together do not all come back together.
                wait = timedelta(
                    seconds=jittered(
                        min(FIRST_RETRY * 2 ** (claim.attempt - 1), LONGEST_RETRY).total_seconds()
                    )
                )
                self._finish(event, last_error=reason, available_at=func.now() + wait)
                counts.to_retry += 1
        else:
            _BROKER.worked()
            self._finish(event, status=OutboxStatus.DISPATCHED, dispatched_at=func.now())
            logger.info("outbox event sent on")
            counts.dispatched += 1
        return False

    def _finish(self, event: SavedEvent, **values: object) -> None:
        with self.session_factory.begin() as session:
            marked = session.execute(
                update(OutboxEvent)
                .where(
                    OutboxEvent.id == event.id,
                    OutboxEvent.status == OutboxStatus.PENDING,
                    OutboxEvent.claimed_by == self.name,
                )
                .values(claimed_by=None, claimed_until=None, **values)
                .returning(OutboxEvent.id)
            ).one_or_none()
            if marked is not None and values.get("status") is OutboxStatus.FAILED:
                # Somebody has to look at it (Doc 08 §17).
                add_task_failure(
                    session,
                    task_name=DISPATCH_TASK,
                    organization_id=event.organization_id,
                    reference={"event_id": str(event.id), "event_type": event.event_type},
                    error_class=str(values.get("last_error") or "TOO_MANY_ATTEMPTS"),
                )
