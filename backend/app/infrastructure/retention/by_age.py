"""Deletes what is older than it may be (ADR 0016). At first it only counts.

An hourly job runs it, and ``python -m app.commands retention`` shows and switches it. Counting and
deleting use the same condition, so what is shown is what goes. Only the clock of the database
decides how old something is.

Each step is a short transaction of its own, so people can work meanwhile, and a run that breaks
off has lost nothing: the next one goes on.
"""

import logging
import time
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import (
    ColumnElement,
    Engine,
    String,
    and_,
    cast,
    delete,
    exists,
    func,
    or_,
    select,
    update,
)
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, aliased, sessionmaker

from app.application.files import FileStorage
from app.common.types import ActionSource, ActorType, OutboxStatus, TaskFailureStatus
from app.domain.complaints.enums import ClosedBy, ComplaintStatus
from app.domain.conversations.runs import ACTIVE
from app.domain.lifecycle import FINISHED
from app.domain.organizations.settings import OrganizationSettings
from app.domain.retention.rules import (
    AUDIT_MONTHS,
    DAYS_COMPARED,
    DAYS_KEPT,
    LEAVE_MONTHS,
    SILENT_DAYS,
    TECHNICAL_DAYS,
    Kind,
    Stop,
    is_much_more,
    is_nearly,
    problem_of_the_clock,
)
from app.infrastructure.database.base import TenantBase
from app.infrastructure.database.limited import allow_longer
from app.infrastructure.database.models import (
    AgentRun,
    AuditEvent,
    AuditReason,
    Complaint,
    Conversation,
    EventReceipt,
    IdempotencyRecord,
    Organization,
    OutboxEvent,
    RetentionDay,
    RetentionSwitch,
    TaskFailure,
    TechnicianTimeOff,
    WorkflowRun,
    WorkOrder,
)
from app.infrastructure.database.one_at_a_time import SomebodyElseError, alone
from app.infrastructure.execution.recovery import CLOSED, system_actor, was_never_handled
from app.infrastructure.repositories.reliability import SqlAuditLog
from app.infrastructure.retention.contents import delete_chats, delete_files, empty_complaint
from app.infrastructure.retention.orphans import FilesWithoutARow

logger = logging.getLogger(__name__)

BY_AGE = "by_age"
# In one transaction. The largest step took 0.2 seconds with 200,000 complaints.
ROWS_AT_ONCE = 5000
CHATS_AT_ONCE = 100
# How many chats and complaints one list has.
FOUND_AT_ONCE = 2000
# Less than the time limit of a task. The next run goes on.
SECONDS_FOR_ONE_RUN = 240.0
# Counting looks at every old row. At first there can be millions of them.
SECONDS_FOR_COUNTING = 120


@dataclass(frozen=True, slots=True, kw_only=True)
class Moments:
    """What is older than these goes. All of them from the clock of the database."""

    now: datetime
    content: datetime
    reasons: datetime
    audit: datetime
    leave: datetime
    technical: datetime
    silent: datetime


def _moments(session: Session, content_months: int) -> Moments:
    def ago(*, months: int = 0, days: int = 0) -> Any:
        return func.now() - func.make_interval(0, months, 0, days)

    now, content, reasons, audit, leave, technical, silent = session.execute(
        select(
            func.now(),
            ago(months=content_months),
            # Never longer than the entry that they belong to.
            ago(months=min(content_months, AUDIT_MONTHS)),
            ago(months=AUDIT_MONTHS),
            ago(months=LEAVE_MONTHS),
            ago(days=TECHNICAL_DAYS),
            ago(days=SILENT_DAYS),
        )
    ).one()
    return Moments(
        now=now,
        content=content,
        reasons=reasons,
        audit=audit,
        leave=leave,
        technical=technical,
        silent=silent,
    )


# --- What is due --------------------------------------------------------------------------


def _in_real_time(table: type[TenantBase], at: Any) -> ColumnElement[bool]:
    """Not older than its organization. Such a row was saved while the clock was wrong, and nobody
    knows how old it is."""
    return exists().where(Organization.id == table.organization_id, Organization.created_at <= at)


def _long_ended(session: Session, before: datetime) -> ColumnElement[bool]:
    """A complaint that ended before that moment, and that nobody needs any more. It counts from its
    last end: ``completed_at`` stays the old one when a reopening is rejected."""
    other = aliased(Complaint)
    # Of a follow-up, or of a complaint of which it was a duplicate. Who works on the open one reads
    # the other one too.
    is_needed = exists().where(
        other.organization_id == Complaint.organization_id,
        or_(
            other.related_complaint_id == Complaint.id,
            other.id == Complaint.related_complaint_id,
        ),
        other.status.not_in(FINISHED),
    )
    conditions = [
        Complaint.status.in_(FINISHED),
        Complaint.status_changed_at < before,
        ~is_needed,
    ]
    # An organization can allow a reopening for longer than that.
    for organization_id, window in _long_windows(session, before):
        conditions.append(
            or_(
                Complaint.organization_id != organization_id,
                Complaint.status != ComplaintStatus.COMPLETED,
                Complaint.closed_by == ClosedBy.ADMIN,
                Complaint.completed_at < window,
            )
        )
    return and_(*conditions)


def _long_windows(session: Session, before: datetime) -> Iterator[tuple[UUID, datetime]]:
    now: datetime = session.scalar(select(func.now()))  # type: ignore[assignment]
    for organization_id, saved in session.execute(select(Organization.id, Organization.settings)):
        days = OrganizationSettings.read(saved).reopen_window_days
        # More than a thousand years is no date any more.
        if (until := now - timedelta(days=min(days, 365_000))) < before:
            yield organization_id, until


def _due_complaints(session: Session, at: Moments) -> ColumnElement[bool]:
    return and_(
        _long_ended(session, at.content),
        Complaint.content_deleted_at.is_(None),
        _in_real_time(Complaint, Complaint.status_changed_at),
    )


# The complaint of a chat, also of one about its job.
_ABOUT = func.coalesce(
    Conversation.linked_complaint_id,
    select(WorkOrder.complaint_id)
    .where(WorkOrder.id == Conversation.linked_work_order_id)
    .scalar_subquery(),
)


def _due_chats(session: Session, at: Moments) -> ColumnElement[bool]:
    chat, about = Conversation, _ABOUT
    ended = exists().where(Complaint.id == about, _long_ended(session, at.content))
    return and_(
        or_(
            and_(about.is_(None), chat.last_activity_at < at.content),
            and_(chat.last_activity_at < at.silent, ended),
        ),
        ~exists().where(AgentRun.conversation_id == chat.id, AgentRun.status.in_(ACTIVE)),
        _in_real_time(chat, chat.last_activity_at),
    )


def _due_events(
    session: Session, at: Moments, workflow_events: Collection[str]
) -> ColumnElement[bool]:
    """Those that a worker has handled. One of the workflow without a receipt got lost, and as long
    as its complaint is open, somebody may have to send it again (``workflows retry-event``)."""
    event = OutboxEvent
    failed = session.scalars(
        select(TaskFailure.reference["event_id"].astext).where(
            TaskFailure.status == TaskFailureStatus.OPEN,
            TaskFailure.reference["event_id"].astext.is_not(None),
        )
    ).all()
    still_open = exists().where(
        cast(Complaint.id, String) == event.payload["complaint_id"].astext,
        Complaint.status.not_in(FINISHED),
    )
    return and_(
        or_(
            and_(
                event.status == OutboxStatus.DISPATCHED,
                event.dispatched_at < at.technical,
            ),
            and_(event.status == OutboxStatus.FAILED, event.created_at < at.technical),
        ),
        cast(event.id, String).not_in(failed),
        or_(event.event_type.not_in(workflow_events), ~was_never_handled(), ~still_open),
        _in_real_time(event, event.created_at),
    )


def _due_repeats(at: Moments) -> ColumnElement[bool]:
    """A workflow can wait for a person for months, and does its last step again then. Without its
    record it would ask the same question twice, and fail."""
    record = IdempotencyRecord
    open_runs = select(cast(WorkflowRun.id, String)).where(
        WorkflowRun.execution_status.not_in(CLOSED)
    )
    of_a_run = and_(record.actor_type != ActorType.USER, record.key.startswith("wf-"))
    # What the assistant has saved from a message stays known as long as the message.
    from_a_chat = record.key.startswith("chat:")
    return and_(
        record.created_at < at.technical,
        or_(~of_a_run, func.substr(record.key, 4, 36).not_in(open_runs)),
        or_(~from_a_chat, record.created_at < at.content),
        _in_real_time(record, record.created_at),
    )


@dataclass(frozen=True, slots=True)
class Look:
    """What was found at one moment, and why nothing may be deleted."""

    at: Moments
    due: Mapping[Kind, int]
    is_on: bool
    stop: Stop | None
    # These are suddenly much more.
    stopped: tuple[Kind, ...] = ()

    @property
    def total(self) -> int:
        return sum(self.due.values())


class NotSwitchedError(Exception):
    """``text`` says why, for the person at the command."""


@dataclass(slots=True, kw_only=True)
class DeletionByAge:
    session_factory: sessionmaker[Session]
    storage: FileStorage
    storage_folder: Path
    content_months: int
    # Every one of these leaves a receipt.
    workflow_events: Collection[str]
    seconds: float = SECONDS_FOR_ONE_RUN
    clock: Callable[[], datetime] = lambda: datetime.now(UTC)
    _ends: float = field(default=0.0, init=False)

    @property
    def _engine(self) -> Engine:
        engine: Engine = self.session_factory.kw["bind"]
        return engine

    @property
    def _files(self) -> FilesWithoutARow:
        return FilesWithoutARow(self.session_factory, self.storage, self.storage_folder)

    # --- Looking --------------------------------------------------------------------------

    def show(self) -> Look:
        """Changes nothing at all."""
        with self.session_factory() as session:
            allow_longer(session, seconds=SECONDS_FOR_COUNTING)
            at = _moments(session, self.content_months)
            found = {kind: self._look(session, kind, at) for kind in Kind}
            due = {kind: count for kind, (count, _) in found.items()}
            switch = session.get(RetentionSwitch, BY_AGE)
            is_on = switch is not None and switch.is_on
            stop = None
            if switch is not None and is_on:
                stop = problem_of_the_clock(
                    database=at.now, ours=self.clock(), last_run=switch.looked_at
                )
            stopped = tuple(
                kind
                for kind, one in found.items()
                if is_on and self._is_much_more(session, kind, at, *one)
            )
        return Look(at=at, due=due, is_on=is_on, stop=stop, stopped=stopped)

    def _where(self, session: Session, kind: Kind, at: Moments) -> tuple[Any, ColumnElement[bool]]:
        """The table, and which of its rows are due."""
        match kind:
            case Kind.EVENTS:
                return OutboxEvent, _due_events(session, at, self.workflow_events)
            case Kind.REPEATS:
                return IdempotencyRecord, _due_repeats(at)
            case Kind.FAILURES:
                return TaskFailure, and_(
                    TaskFailure.status != TaskFailureStatus.OPEN,
                    TaskFailure.resolved_at < at.technical,
                )
            case Kind.REASONS:
                return AuditReason, and_(
                    AuditReason.created_at < at.reasons,
                    _in_real_time(AuditReason, AuditReason.created_at),
                )
            case Kind.LEAVE:
                return TechnicianTimeOff, and_(
                    TechnicianTimeOff.ends_at < at.leave,
                    # A leave of before the organization is entered later.
                    _in_real_time(TechnicianTimeOff, TechnicianTimeOff.created_at),
                )
            case Kind.AUDIT:
                return AuditEvent, and_(
                    AuditEvent.created_at < at.audit,
                    _in_real_time(AuditEvent, AuditEvent.created_at),
                )
            case Kind.CHATS:
                return Conversation, _due_chats(session, at)
            case Kind.COMPLAINTS:
                return Complaint, _due_complaints(session, at)
            case Kind.FILES:
                raise ValueError("files are in no table")

    def _look(self, session: Session, kind: Kind, at: Moments) -> tuple[int, int | None]:
        """How many are due. For files, also from how many on somebody has to look at it."""
        if kind is Kind.FILES:
            return self._files.look()
        table, due = self._where(session, kind, at)
        return session.scalar(select(func.count()).select_from(table).where(due)) or 0, None

    # --- What stops it --------------------------------------------------------------------

    def _usual(self, session: Session, kind: Kind, at: Moments) -> int | None:
        day = RetentionDay
        return session.scalar(
            select(func.max(day.due)).where(
                day.kind == kind.value,
                day.day > at.now.astimezone(UTC).date() - timedelta(days=DAYS_COMPARED),
                day.is_fine,
            )
        )

    def _is_much_more(
        self, session: Session, kind: Kind, at: Moments, due: int, most: int | None
    ) -> bool:
        usual = self._usual(session, kind, at)
        return is_much_more(due, usual=usual) if most is None else due > max(most, usual or 0)

    def _note(
        self,
        session: Session,
        kind: Kind,
        at: Moments,
        due: int,
        *,
        is_fine: bool,
        deleted: int = 0,
    ) -> None:
        """The largest number of the day. Somebody's yes counts for the whole day."""
        day = RetentionDay
        new = insert(day).values(
            kind=kind.value,
            day=at.now.astimezone(UTC).date(),
            due=due,
            deleted=deleted,
            is_fine=is_fine,
        )
        session.execute(
            new.on_conflict_do_update(
                index_elements=[day.kind, day.day],
                set_={
                    "due": func.greatest(day.due, new.excluded.due),
                    "deleted": day.deleted + new.excluded.deleted,
                    "is_fine": new.excluded.is_fine,
                },
            )
        )

    # --- The hourly run -------------------------------------------------------------------

    def run(self) -> Mapping[Kind, int]:
        """Only counts, or deletes. How much of each kind was deleted."""
        try:
            with alone(self._engine):
                return self._run()
        except SomebodyElseError:
            logger.info("the deletion of old data waits for a backup or a migration")
            return {}

    def _run(self) -> Mapping[Kind, int]:
        self._ends = time.monotonic() + self.seconds
        with self.session_factory.begin() as session:
            at = _moments(session, self.content_months)
            session.execute(insert(RetentionSwitch).values(name=BY_AGE).on_conflict_do_nothing())
            switch = session.get_one(RetentionSwitch, BY_AGE)
            is_on = switch.is_on
            if is_on:
                stop = problem_of_the_clock(
                    database=at.now, ours=self.clock(), last_run=switch.looked_at
                )
                switch.stopped = None if stop is None else stop.value
                if stop is not None:
                    logger.warning("the deletion of old data has stopped", extra={"kind": stop})
                    return {}
            switch.looked_at = at.now
            session.execute(
                delete(RetentionDay).where(
                    RetentionDay.day < at.now.astimezone(UTC).date() - timedelta(days=DAYS_KEPT)
                )
            )
        end, deleted = self._ends, {}
        for place, kind in enumerate(Kind):
            # What is not used by one is there for the next ones. So a kind with millions of rows
            # takes no time from the others.
            left = max(end - time.monotonic(), 0.0)
            self._ends = time.monotonic() + left / (len(Kind) - place)
            deleted[kind] = self._one_kind(kind, at, is_on=is_on)
        return deleted

    def _one_kind(self, kind: Kind, at: Moments, *, is_on: bool) -> int:
        with self.session_factory.begin() as session:
            allow_longer(session, seconds=SECONDS_FOR_COUNTING)
            due, most = self._look(session, kind, at)
            is_fine = not is_on or not self._is_much_more(session, kind, at, due, most)
            self._note(session, kind, at, due, is_fine=is_fine)
        if not is_fine:
            logger.warning(
                "much more is due than usual, so nothing is deleted", extra={"kind": kind, "n": due}
            )
            return 0
        if not is_on or not due:
            return 0
        deleted = 0
        while time.monotonic() < self._ends and (found := self._step(kind, at)):
            deleted += found
        if deleted:
            with self.session_factory.begin() as session:
                self._note(session, kind, at, due, is_fine=True, deleted=deleted)
            logger.info("old data was deleted", extra={"kind": kind, "n": deleted})
        return deleted

    # --- One step -------------------------------------------------------------------------

    def _step(self, kind: Kind, at: Moments) -> int:
        """0: nothing is left, or somebody has it at this moment."""
        if kind is Kind.FILES:
            return self._files.delete()
        if kind is Kind.COMPLAINTS:
            return self._step_of_complaints(at)
        if kind is Kind.CHATS:
            return self._step_of_chats(at)
        with self.session_factory.begin() as session:
            table, due = self._where(session, kind, at)
            found = select(table.id).where(due).limit(ROWS_AT_ONCE)
            # Who works on a row at this moment keeps it. The next run comes in an hour. Nobody can
            # work on an audit entry, and to lock one needs a right that the app does not have.
            if kind is not Kind.AUDIT:
                found = found.with_for_update(skip_locked=True, of=table)
            ids = session.scalars(found).all()
            session.execute(delete(table).where(table.id.in_(ids)))
            if kind is Kind.EVENTS:
                # Never without their event, and never an event without them: ``resend_lost_events``
                # would send it again.
                session.execute(delete(EventReceipt).where(EventReceipt.event_id.in_(ids)))
            return len(ids)

    def _step_of_chats(self, at: Moments) -> int:
        """To find them takes longer than to delete them, so one list is for many transactions."""
        with self.session_factory() as session:
            found = session.execute(
                select(Conversation.id, _ABOUT).where(_due_chats(session, at)).limit(FOUND_AT_ONCE)
            ).all()
        done = 0
        for start in range(0, len(found), CHATS_AT_ONCE):
            if time.monotonic() >= self._ends:
                break
            with self.session_factory.begin() as session:
                some = {chat: about for chat, about in found[start : start + CHATS_AT_ONCE]}
                done += delete_chats(session, self._still_due(session, at, some))
        return done

    @staticmethod
    def _still_due(
        session: Session, at: Moments, chats: Mapping[UUID, UUID | None]
    ) -> Sequence[UUID]:
        """Asked again under the lock: somebody may have written in it a moment ago, or may have
        reported a follow-up. By ID, because the whole question takes half a second."""
        about = {one for one in chats.values() if one is not None}
        ended = set(
            session.scalars(
                select(Complaint.id).where(
                    Complaint.id.in_(about), _long_ended(session, at.content)
                )
            )
        )
        chat = Conversation
        return session.scalars(
            select(chat.id)
            .where(
                or_(
                    and_(
                        chat.id.in_([id for id, one in chats.items() if one is None]),
                        chat.last_activity_at < at.content,
                    ),
                    and_(
                        chat.id.in_([id for id, one in chats.items() if one in ended]),
                        chat.last_activity_at < at.silent,
                    ),
                )
            )
            .with_for_update(skip_locked=True)
        ).all()

    def _step_of_complaints(self, at: Moments) -> int:
        """Each in a transaction of its own, because each has many rows."""
        with self.session_factory() as session:
            ids = session.scalars(
                select(Complaint.id).where(_due_complaints(session, at)).limit(FOUND_AT_ONCE)
            ).all()
        done = 0
        for complaint_id in ids:
            if time.monotonic() >= self._ends:
                break
            done += self._one_complaint(complaint_id, at)
        return done

    def _one_complaint(self, complaint_id: UUID, at: Moments) -> int:
        with self.session_factory.begin() as session:
            # Asked again under the lock: somebody may have reported a follow-up a moment ago.
            organization_id = session.scalar(
                select(Complaint.organization_id)
                .where(Complaint.id == complaint_id, _due_complaints(session, at))
                .with_for_update(skip_locked=True, of=Complaint)
            )
            if organization_id is None:
                return 0
            files = empty_complaint(session, organization_id, complaint_id)
            note_deleted_content(
                session, organization_id, complaint_id, files=len(files), because="age"
            )
        delete_files(self.session_factory, self.storage, files)
        return 1

    # --- The switch -----------------------------------------------------------------------

    def switch_on(self, *, total: int) -> Look:
        """``total``: what the person has read. When it is quite another number now, they look
        again."""
        look = self.show()
        if look.is_on:
            raise NotSwitchedError("It is switched on already.")
        if not is_nearly(total, look.total):
            raise NotSwitchedError(
                f"The total is {look.total} now, and not {total}. Look at the numbers again."
            )
        self._change(look, is_on=True)
        return look

    def switch_off(self) -> None:
        with self.session_factory.begin() as session:
            changed = session.execute(
                update(RetentionSwitch)
                .where(RetentionSwitch.name == BY_AGE, RetentionSwitch.is_on)
                .values(is_on=False, changed_at=func.now(), stopped=None)
                .returning(RetentionSwitch.name)
            ).all()
            if not changed:
                raise NotSwitchedError("It is switched off already.")
            _note_the_switch(session, "retention.switched_off")

    def approve(self, *, total: int) -> Look:
        """After a stop. What is due now counts as usual for today."""
        look = self.show()
        if not look.is_on:
            raise NotSwitchedError("It is switched off, so nothing has stopped.")
        if not is_nearly(total, look.total):
            raise NotSwitchedError(
                f"The total is {look.total} now, and not {total}. Look at the numbers again."
            )
        self._change(look, is_on=True, action="retention.approved")
        return look

    def _change(self, look: Look, *, is_on: bool, action: str = "retention.switched_on") -> None:
        with self.session_factory.begin() as session:
            values = {"is_on": is_on, "looked_at": func.now(), "stopped": None}
            if action == "retention.switched_on":
                values["changed_at"] = func.now()
            session.execute(
                insert(RetentionSwitch)
                .values(name=BY_AGE, **values)
                .on_conflict_do_update(index_elements=[RetentionSwitch.name], set_=values)
            )
            for kind, due in look.due.items():
                self._note(session, kind, look.at, due, is_fine=True)
            _note_the_switch(session, action, look.due)


def note_deleted_content(
    session: Session,
    organization_id: UUID,
    complaint_id: UUID,
    *,
    files: int,
    because: str,
    source: ActionSource = ActionSource.WORKER,
) -> None:
    SqlAuditLog(session, system_actor(organization_id, source)).record(
        action="complaint.content_deleted",
        resource_type="complaint",
        resource_id=complaint_id,
        code=because,
        changes={"files": files},
    )


def _note_the_switch(session: Session, action: str, due: Mapping[Kind, int] | None = None) -> None:
    """In every organization: it is about the data of all of them."""
    changes = None if due is None else {kind.value: n for kind, n in due.items() if n}
    for organization_id in session.scalars(select(Organization.id)):
        SqlAuditLog(session, system_actor(organization_id, ActionSource.COMMAND)).record(
            action=action,
            resource_type="organization",
            resource_id=organization_id,
            changes=changes,
        )
