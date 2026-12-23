"""When the technician works, is away, and has jobs with a planned time (Doc 09 §25.2)."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import ClassVar
from zoneinfo import ZoneInfo

from app.application.context import ActorContext
from app.application.permissions import Permission
from app.application.ports import UnitOfWorkFactory
from app.application.setup.technicians import own_profile
from app.application.work_orders.ports import WorkOrderRecord
from app.domain.technicians.availability import Period, WorkShift, is_at_work, next_free_time
from app.domain.work_orders.enums import WorkOrderStatus
from app.domain.work_orders.rules import CLOSED_WORK

# Nobody has more open jobs than this.
_MOST_JOBS = 100


@dataclass(frozen=True, slots=True, kw_only=True)
class MySchedule:
    now: datetime
    # The technician's own clock. The work hours are on it.
    time_zone: str
    work_hours: Sequence[WorkShift]
    # What has not ended yet and is not cancelled, the next first.
    time_off: Sequence[Period]
    at_work_now: bool
    # None: not within the next weeks.
    next_at_work: datetime | None
    open_jobs: int
    # Open jobs with a planned time, the next first.
    planned: Sequence[WorkOrderRecord]


class GetMySchedule:
    """The technician comes from the signed-in person, never from the request."""

    required_permission: ClassVar[Permission] = Permission.WORK_ORDER_READ_ASSIGNED

    def __init__(self, open_unit_of_work: UnitOfWorkFactory) -> None:
        self._open_unit_of_work = open_unit_of_work

    def execute(self, actor: ActorContext) -> MySchedule:
        actor.require(self.required_permission)
        now = datetime.now(UTC)
        with self._open_unit_of_work(actor) as uow:
            (facts,) = uow.technicians.facts(now=now, technician_ids=[own_profile(uow, actor)])
            jobs = uow.work.assigned_page(
                statuses=frozenset(WorkOrderStatus) - CLOSED_WORK, after_id=None, limit=_MOST_JOBS
            )
        zone = ZoneInfo(facts.time_zone)
        planned = [(job.scheduled_start, job) for job in jobs if job.scheduled_start is not None]
        return MySchedule(
            now=now,
            time_zone=facts.time_zone,
            work_hours=facts.shifts,
            time_off=sorted(facts.time_off, key=lambda period: period.start),
            at_work_now=is_at_work(facts.shifts, zone, facts.time_off, now),
            next_at_work=next_free_time(facts.shifts, zone, facts.time_off, now),
            open_jobs=facts.open_jobs,
            planned=[job for _, job in sorted(planned, key=lambda one: one[0])],
        )
