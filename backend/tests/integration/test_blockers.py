"""A technician cannot go on, and what a report starts with (ADR 0013, Part B)."""

from collections.abc import Callable
from decimal import Decimal
from functools import partial
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.application.complaints.cancel import CancelComplaintByAdmin
from app.application.work_orders.ports import NewWorkUpdate
from app.application.work_orders.read import GetWorkOrder, ListAssignedWorkOrders
from app.application.work_orders.readiness import GetCompletionReadiness
from app.common.exceptions import (
    BlockerNotOpenError,
    IdempotencyKeyReusedError,
    InvalidInputError,
    NotFoundError,
    PermissionDeniedError,
    WorkOrderStateError,
)
from app.domain.organizations.enums import Role
from app.domain.work_orders.completion import CompletionContent
from app.domain.work_orders.enums import (
    BlockerEnd,
    BlockerReason,
    WorkUpdateType,
)
from app.domain.work_orders.rules import WorkOrderAction
from app.infrastructure.database.models import AuditEvent, WorkOrderBlocker
from tests.integration.signin import error_code
from tests.integration.test_intake import Http, key, make_intake, together
from tests.integration.test_work import FIXED, INCOMPLETE, NOT_FIXED, Work
from tests.integration.world import World

pytestmark = pytest.mark.integration


@pytest.fixture
def work(session_factory: Any, org_a: World) -> Work:
    return Work(make_intake(session_factory, org_a))


@pytest.fixture
def http(signed_in_app: FastAPI, org_a: World) -> Http:
    return Http(signed_in_app, org_a)


def rows(work: Work, complaint_id: UUID) -> list[WorkOrderBlocker]:
    with work.session_factory() as session:
        return list(
            session.scalars(
                select(WorkOrderBlocker)
                .where(WorkOrderBlocker.work_order_id == work.order(complaint_id).id)
                .order_by(WorkOrderBlocker.created_at)
            )
        )


def audited(work: Work, complaint_id: UUID, action: str) -> list[dict[str, Any]]:
    with work.session_factory() as session:
        found = session.scalars(
            select(AuditEvent).where(
                AuditEvent.resource_id == work.order(complaint_id).id, AuditEvent.action == action
            )
        )
        return [dict(one.changes or {}) for one in found]


# --- Reporting and ending -------------------------------------------------------------------


def test_a_blocker_is_no_status(work: Work) -> None:
    complaint_id = work.assigned()
    order, status = work.order(complaint_id), work.status(complaint_id)
    events = len(work.events())

    blocker = work.block(complaint_id, "  The cellar is locked. ", reason=BlockerReason.NO_ACCESS)

    assert (blocker.description, blocker.ended_at) == ("The cellar is locked.", None)
    after = work.order(complaint_id)
    assert (after.status, after.version) == (order.status, order.version)
    assert (work.status(complaint_id), len(work.events())) == (status, events)
    (told,) = audited(work, complaint_id, "work_order.blocker_reported")
    assert told["reason"] == "no_access"
    assert "cellar" not in str(told)
    for reader in (work.technician, work.admin):
        seen = GetWorkOrder(work.uow).execute(reader, order.id)
        assert [one.id for one in seen.blockers] == [blocker.id]
    mine = GetWorkOrder(work.uow).execute(work.technician, order.id).allowed_actions
    assert mine == [WorkOrderAction.START, WorkOrderAction.END_BLOCKER]
    listed = ListAssignedWorkOrders(work.uow).execute(work.technician, limit=50)
    assert [
        job.blocker.id
        for job in listed
        if job.work_order.id == order.id and job.blocker is not None
    ] == [blocker.id]

    # The work can start with it.
    work.start(complaint_id)
    ended = work.go_on(complaint_id, blocker.id)

    assert (ended.ended_how, ended.ended_by) == (BlockerEnd.BY_TECHNICIAN, blocker.reported_by)
    assert len(audited(work, complaint_id, "work_order.blocker_ended")) == 1
    again = work.block(complaint_id)
    assert [one.id for one in rows(work, complaint_id)] == [blocker.id, again.id]


def test_one_blocker_at_a_time(work: Work) -> None:
    complaint_id = work.started()

    results = together(
        partial(work.block, complaint_id, "One."), partial(work.block, complaint_id, "Two.")
    )

    assert sorted(type(one).__name__ for one in results) == ["AlreadyBlockedError", "BlockerRecord"]
    (row,) = rows(work, complaint_id)
    # The database refuses it too.
    with pytest.raises(IntegrityError), work.session_factory.begin() as session:
        session.add(
            WorkOrderBlocker(
                organization_id=row.organization_id,
                work_order_id=row.work_order_id,
                reason=row.reason,
                description="Three.",
                reported_by_user_id=row.reported_by_user_id,
            )
        )


def test_sending_twice_is_one_blocker_and_one_end(work: Work) -> None:
    complaint_id = work.started()

    first, second = (work.block(complaint_id, key="same") for _ in range(2))
    assert first == second
    with pytest.raises(IdempotencyKeyReusedError):
        work.block(complaint_id, "Another text.", key="same")
    done, again = (work.go_on(complaint_id, first.id, key="end") for _ in range(2))
    assert done == again
    # The button of an old screen does not end the next one.
    work.block(complaint_id)
    with pytest.raises(BlockerNotOpenError):
        work.go_on(complaint_id, first.id)
    assert [row.ended_at is None for row in rows(work, complaint_id)] == [False, True]
    with pytest.raises(NotFoundError):
        work.go_on(complaint_id, uuid4())


def test_a_blocker_needs_a_job_that_is_not_done(work: Work) -> None:
    complaint_id = work.started()
    with pytest.raises(InvalidInputError):
        work.block(complaint_id, "  ")
    work.submit(complaint_id, INCOMPLETE)
    work.go_on(complaint_id, work.block(complaint_id).id)
    work.submit(complaint_id)
    with pytest.raises(WorkOrderStateError):
        work.block(complaint_id)


# --- What ends it ---------------------------------------------------------------------------


def _release(work: Work, complaint_id: UUID) -> None:
    work.release(complaint_id)


def _report(work: Work, complaint_id: UUID) -> None:
    work.submit(complaint_id, NOT_FIXED)


def _cancel(work: Work, complaint_id: UUID) -> None:
    complaint = work.intake.row(complaint_id)
    CancelComplaintByAdmin(work.uow).execute(
        work.admin,
        complaint_id,
        reason="Wrong site.",
        expected_version=complaint.version,
        idempotency_key=key(),
    )


@pytest.mark.parametrize(
    ("act", "how"),
    [
        (_release, BlockerEnd.RELEASED),
        (_report, BlockerEnd.REPORTED),
        (_cancel, BlockerEnd.CANCELLED),
    ],
)
def test_a_step_that_ends_the_work_ends_the_blocker(
    work: Work, act: Callable[[Work, UUID], None], how: BlockerEnd
) -> None:
    complaint_id = work.started()
    earlier = work.block(complaint_id)
    work.go_on(complaint_id, earlier.id)
    blocker = work.block(complaint_id, "No key.")

    act(work, complaint_id)

    first, last = rows(work, complaint_id)
    assert (last.id, last.ended_how, last.ended_at is None) == (blocker.id, how, False)
    assert last.ended_by_user_id is not None
    # What ended before stays as it was.
    assert first.ended_how is BlockerEnd.BY_TECHNICIAN


def test_an_incomplete_report_does_not_end_it(work: Work) -> None:
    complaint_id = work.started()
    work.block(complaint_id)
    work.submit(complaint_id, INCOMPLETE)
    assert rows(work, complaint_id)[0].ended_at is None


def test_the_answers_that_complete_the_report_end_it(work: Work) -> None:
    complaint_id = work.started()
    work.block(complaint_id)
    work.submit(complaint_id, INCOMPLETE)
    work.play()
    work.intake.answer(
        work.question(complaint_id).id,
        actor=work.technician,
        answers={"observations": "It drains.", "outcome": "fixed"},
    )
    assert rows(work, complaint_id)[0].ended_how is BlockerEnd.REPORTED


# --- Who may --------------------------------------------------------------------------------


def test_only_the_technician_of_the_job(work: Work, org_b: World) -> None:
    complaint_id = work.started()
    order_id = work.order(complaint_id).id
    blocker = work.block(complaint_id, key="mine")
    second, _ = work.second_technician()
    foreign = org_b.person(Role.TECHNICIAN)

    for other in (second, foreign):
        attempts: tuple[Callable[[], Any], ...] = (
            partial(work.block, complaint_id, actor=other),
            partial(work.go_on, complaint_id, blocker.id, actor=other),
            partial(GetCompletionReadiness(work.uow).execute, other, order_id),
        )
        for act in attempts:
            with pytest.raises(NotFoundError):
                act()
    for person in (work.admin, work.customer):
        with pytest.raises(PermissionDeniedError):
            work.block(complaint_id, actor=person)
        with pytest.raises(PermissionDeniedError):
            work.go_on(complaint_id, blocker.id, actor=person)
        with pytest.raises(PermissionDeniedError):
            GetCompletionReadiness(work.uow).execute(person, order_id)

    work.release(complaint_id)
    after: tuple[Callable[[], Any], ...] = (
        partial(work.block, complaint_id),
        # Also the same request again gives nothing back.
        partial(work.block, complaint_id, key="mine"),
        partial(work.go_on, complaint_id, blocker.id),
        partial(GetCompletionReadiness(work.uow).execute, work.technician, order_id),
    )
    for act in after:
        with pytest.raises(NotFoundError):
            act()


def test_the_blocker_of_another_job_is_not_found(work: Work) -> None:
    one, two = work.started(), work.started()
    blocker = work.block(one)
    with pytest.raises(NotFoundError):
        work.go_on(two, blocker.id)
    assert rows(work, one)[0].ended_at is None


# --- What a report starts with --------------------------------------------------------------


def test_the_report_starts_with_what_was_written_down(work: Work) -> None:
    complaint_id = work.assigned()
    order_id = work.order(complaint_id).id
    readiness = GetCompletionReadiness(work.uow)
    with pytest.raises(WorkOrderStateError):
        readiness.execute(work.technician, order_id)
    work.start(complaint_id)
    assert readiness.execute(work.technician, order_id).starts_with == CompletionContent()
    for type_, text, value, unit in (
        (WorkUpdateType.WORK_PERFORMED, "Changed the seal.", None, None),
        (WorkUpdateType.MEASUREMENT, "Outlet", Decimal("2.50"), "bar"),
        (WorkUpdateType.PART_USED, "Seal 12 mm", None, None),
        (WorkUpdateType.NOTE, "Bring a ladder.", None, None),
    ):
        update = NewWorkUpdate(update_type=type_, description=text, value=value, unit=unit)
        work.note(complaint_id, update=update)

    found = readiness.execute(work.technician, order_id)

    assert found.starts_with == CompletionContent(
        work_performed=("Changed the seal.",),
        observations=("Outlet: 2.50 bar",),
        parts_used=("Seal 12 mm",),
    )
    assert found.missing_fields == ("outcome",)
    # After a report, only what is new comes on top of it.
    work.submit(complaint_id, INCOMPLETE)
    work.note(complaint_id, "It drains.")
    found = readiness.execute(work.technician, order_id)
    assert found.starts_with.work_performed == INCOMPLETE.work_performed
    assert found.starts_with.observations == ("It drains.",)
    assert GetWorkOrder(work.uow).execute(work.technician, order_id).readiness == found
    # An admin sends no report.
    assert GetWorkOrder(work.uow).execute(work.admin, order_id).readiness is None
    work.submit(complaint_id, FIXED)
    assert GetWorkOrder(work.uow).execute(work.technician, order_id).readiness is None


# --- HTTP -----------------------------------------------------------------------------------


def test_blockers_over_http(http: Http, work: Work) -> None:
    complaint_id = work.started()
    order = f"/work-orders/{work.order(complaint_id).id}"
    body = {"reason": "not_safe", "description": "The cable is open."}

    reported = http(Role.TECHNICIAN, f"{order}/blockers", body)
    assert reported.status_code == 201
    blocker = reported.json()
    assert (blocker["reason"], blocker["ended_at"]) == ("not_safe", None)
    assert error_code(http(Role.TECHNICIAN, f"{order}/blockers", body)) == (409, "ALREADY_BLOCKED")
    wrong = http(Role.TECHNICIAN, f"{order}/blockers", body | {"reason": "tired"})
    assert wrong.status_code == 422
    blocked = http(Role.ADMIN, "/admin/complaints/blocked?limit=100").json()
    (listed,) = [
        one for one in blocked["items"] if one["complaint"]["complaint_id"] == str(complaint_id)
    ]
    assert listed["why"] == "technician_blocked"
    assert listed["complaint"]["blocker"]["description"] == body["description"]

    part = {"observation_type": "part_used", "description": "Seal 12 mm"}
    assert http(Role.TECHNICIAN, f"{order}/observations", part).status_code == 201
    seen = http(Role.TECHNICIAN, order).json()
    assert seen["blocker"]["blocker_id"] == blocker["blocker_id"]
    assert seen["report_start"]["parts_used"] == ["Seal 12 mm"]
    assert "work_performed" in seen["report_start"]["missing_fields"]

    end = f"{order}/blockers/{blocker['blocker_id']}/end"
    assert http(Role.TECHNICIAN, end, method="POST").json()["ended_how"] == "by_technician"
    assert error_code(http(Role.TECHNICIAN, end, method="POST")) == (409, "BLOCKER_NOT_OPEN")
    seen = http(Role.ADMIN, order).json()
    assert (seen["blocker"], seen["report_start"]) == (None, None)
    assert [one["blocker_id"] for one in seen["earlier_blockers"]] == [blocker["blocker_id"]]
