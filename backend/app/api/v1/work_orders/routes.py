"""The work of technicians, and what admins do with a work order (Doc 09 §12, §26.9)."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, status

from app.api.dependencies.context import CurrentActor, IdempotencyKey, UnitOfWorkFactoryDep
from app.api.pagination import decode_cursor, encode_cursor
from app.api.v1.work_orders.schemas import (
    STATUSES,
    AssignedFilter,
    AssignedWorkOrder,
    AssignedWorkOrderPage,
    BlockerBody,
    BlockerOut,
    CompletionBody,
    CompletionOut,
    MyScheduleOut,
    ObservationBody,
    ReleaseBody,
    RequiredSkillsBody,
    RequiredSkillsOut,
    StartBody,
    WorkOrderOut,
    WorkOrderSummary,
    WorkUpdateOut,
)
from app.application.work_orders.blockers import EndBlocker, ReportBlocker
from app.application.work_orders.ports import NewWorkUpdate
from app.application.work_orders.read import GetWorkOrder, ListAssignedWorkOrders
from app.application.work_orders.release import ReleaseAssignment
from app.application.work_orders.schedule import GetMySchedule
from app.application.work_orders.skills import (
    GetWorkOrderRequiredSkills,
    RequiredSkillInput,
    SetWorkOrderRequiredSkills,
)
from app.application.work_orders.technician import AddWorkUpdate, StartWork, SubmitCompletion
from app.domain.work_orders.completion import CompletionContent

router = APIRouter(prefix="/work-orders", tags=["work orders"])
schedule_router = APIRouter(prefix="/technician/schedule", tags=["technician"])


@schedule_router.get("")
def get_my_schedule(actor: CurrentActor, uow: UnitOfWorkFactoryDep) -> MyScheduleOut:
    """The caller's own work hours, time off, and open jobs with a planned time."""
    return MyScheduleOut.of(GetMySchedule(uow).execute(actor))


@router.get("/assigned")
def list_assigned_work_orders(
    actor: CurrentActor,
    uow: UnitOfWorkFactoryDep,
    status: AssignedFilter | None = None,
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
) -> AssignedWorkOrderPage:
    """The technician's own work orders, newest first."""
    rows = ListAssignedWorkOrders(uow).execute(
        actor,
        statuses=None if status is None else STATUSES[status],
        after_id=decode_cursor(cursor),
        limit=limit + 1,
    )
    page = rows[:limit]
    return AssignedWorkOrderPage(
        items=[AssignedWorkOrder.of_job(row) for row in page],
        next_cursor=encode_cursor(page[-1].work_order.id) if len(rows) > limit else None,
    )


@router.get("/{work_order_id}")
def get_work_order(
    work_order_id: UUID, actor: CurrentActor, uow: UnitOfWorkFactoryDep
) -> WorkOrderOut:
    return WorkOrderOut.of_details(GetWorkOrder(uow).execute(actor, work_order_id))


@router.post("/{work_order_id}/start")
def start_work(
    work_order_id: UUID,
    body: StartBody,
    actor: CurrentActor,
    uow: UnitOfWorkFactoryDep,
    idempotency_key: IdempotencyKey,
) -> WorkOrderSummary:
    return WorkOrderSummary.of(
        StartWork(uow).execute(
            actor,
            work_order_id,
            expected_version=body.expected_version,
            idempotency_key=idempotency_key,
        )
    )


@router.post("/{work_order_id}/observations", status_code=status.HTTP_201_CREATED)
def add_observation(
    work_order_id: UUID,
    body: ObservationBody,
    actor: CurrentActor,
    uow: UnitOfWorkFactoryDep,
    idempotency_key: IdempotencyKey,
) -> WorkUpdateOut:
    """While the technician works. Nothing is changed or deleted later."""
    update = NewWorkUpdate(
        update_type=body.observation_type,
        description=body.description,
        value=body.value,
        unit=body.unit,
        observed_at=body.observed_at,
    )
    return WorkUpdateOut.of(
        AddWorkUpdate(uow).execute(actor, work_order_id, update, idempotency_key=idempotency_key)
    )


@router.post("/{work_order_id}/blockers", status_code=status.HTTP_201_CREATED)
def report_blocker(
    work_order_id: UUID,
    body: BlockerBody,
    actor: CurrentActor,
    uow: UnitOfWorkFactoryDep,
    idempotency_key: IdempotencyKey,
) -> BlockerOut:
    """The technician cannot go on. The status of the job stays as it is."""
    return BlockerOut.of(
        ReportBlocker(uow).execute(
            actor,
            work_order_id,
            reason=body.reason,
            description=body.description,
            idempotency_key=idempotency_key,
        )
    )


@router.post("/{work_order_id}/blockers/{blocker_id}/end")
def end_blocker(
    work_order_id: UUID,
    blocker_id: UUID,
    actor: CurrentActor,
    uow: UnitOfWorkFactoryDep,
    idempotency_key: IdempotencyKey,
) -> BlockerOut:
    """The technician can go on. A release, a complete report, and a cancellation end it too."""
    return BlockerOut.of(
        EndBlocker(uow).execute(actor, work_order_id, blocker_id, idempotency_key=idempotency_key)
    )


@router.post("/{work_order_id}/completion")
def submit_completion(
    work_order_id: UUID,
    body: CompletionBody,
    actor: CurrentActor,
    uow: UnitOfWorkFactoryDep,
    idempotency_key: IdempotencyKey,
) -> CompletionOut:
    """An admin reviews every complete report. This never closes the complaint."""
    result = SubmitCompletion(uow).execute(
        actor,
        work_order_id,
        CompletionContent(
            work_performed=tuple(body.work_performed),
            observations=tuple(body.observations),
            parts_used=tuple(body.parts_used),
            outcome=body.outcome,
            outcome_explanation=body.outcome_explanation,
            technician_notes=body.technician_notes,
        ),
        evidence_ids=body.evidence_ids,
        expected_version=body.expected_version,
        idempotency_key=idempotency_key,
    )
    return CompletionOut.of(result)


@router.post("/{work_order_id}/release")
def release_assignment(
    work_order_id: UUID,
    body: ReleaseBody,
    actor: CurrentActor,
    uow: UnitOfWorkFactoryDep,
    idempotency_key: IdempotencyKey,
) -> WorkOrderSummary:
    """An admin takes the job away from the technician. A new assignment review follows."""
    return WorkOrderSummary.of(
        ReleaseAssignment(uow).execute(
            actor,
            work_order_id,
            reason=body.reason,
            expected_version=body.expected_version,
            idempotency_key=idempotency_key,
        )
    )


@router.get("/{work_order_id}/required-skills")
def get_required_skills(
    work_order_id: UUID, actor: CurrentActor, uow: UnitOfWorkFactoryDep
) -> RequiredSkillsOut:
    return RequiredSkillsOut.of(GetWorkOrderRequiredSkills(uow).execute(actor, work_order_id))


@router.put("/{work_order_id}/required-skills")
def set_required_skills(
    work_order_id: UUID, body: RequiredSkillsBody, actor: CurrentActor, uow: UnitOfWorkFactoryDep
) -> RequiredSkillsOut:
    """Replaces the list. Returns `409` after a technician was assigned."""
    return RequiredSkillsOut.of(
        SetWorkOrderRequiredSkills(uow).execute(
            actor,
            work_order_id,
            [RequiredSkillInput(skill.skill_id, skill.requirement) for skill in body.skills],
            expected_version=body.expected_version,
        )
    )
