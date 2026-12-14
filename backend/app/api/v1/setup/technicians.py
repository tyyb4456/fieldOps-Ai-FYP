"""Technicians, and when they are away (Doc 09 §26.3)."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, status

from app.api.dependencies.context import CurrentActor, IdempotencyKey, UnitOfWorkFactoryDep
from app.api.pagination import decode_cursor, encode_cursor, next_cursor
from app.api.v1.complaints.routes import Limit, SearchText
from app.api.v1.setup.schemas import (
    AvailabilityOut,
    AvailabilityPage,
    SetupSaved,
    TechnicianCreate,
    TechnicianDetailsOut,
    TechnicianOut,
    TechnicianPage,
    TechnicianRegionsUpdate,
    TechnicianSkillsUpdate,
    TechnicianUpdate,
    TechnicianWorkHoursUpdate,
    TimeOffCreate,
    TimeOffCreated,
    TimeOffPage,
)
from app.application.setup.common import Edit
from app.application.setup.read import (
    GetTechnician,
    ListAvailability,
    ListOwnTimeOff,
    ListTechnicians,
    ListTechnicianTimeOff,
)
from app.application.setup.technicians import (
    AddOwnTimeOff,
    AddTechnicianTimeOff,
    CancelOwnTimeOff,
    CancelTechnicianTimeOff,
    SetTechnicianRegions,
    SetTechnicianSkills,
    SetTechnicianWorkHours,
    TechnicianInput,
    TechnicianSkillInput,
    TimeOffInput,
    UpsertTechnician,
)
from app.application.setup.views import Page, TechnicianFilter
from app.domain.setup.enums import InvitationState, SetupWarning
from app.domain.technicians.availability import Period
from app.domain.technicians.enums import TechnicianStatus

router = APIRouter(prefix="/admin/technicians", tags=["setup"])
own_router = APIRouter(prefix="/technician/time-off", tags=["technician"])


@router.get("")
def list_technicians(
    actor: CurrentActor,
    uow: UnitOfWorkFactoryDep,
    q: SearchText = None,
    technician_status: Annotated[TechnicianStatus | None, Query(alias="status")] = None,
    skill: UUID | None = None,
    region: UUID | None = None,
    invitation_status: InvitationState | None = None,
    warning: SetupWarning | None = None,
    cursor: str | None = None,
    limit: Limit = 25,
) -> TechnicianPage:
    """Ordered by name."""
    wanted = TechnicianFilter(
        status=technician_status,
        skill_id=skill,
        region_id=region,
        invitation_status=invitation_status,
        warning=warning,
    )
    page = Page(after_id=decode_cursor(cursor), limit=limit + 1, text=q)
    rows = ListTechnicians(uow).execute(actor, page, wanted)
    return TechnicianPage(
        items=[TechnicianOut.model_validate(row) for row in rows[:limit]],
        next_cursor=next_cursor(rows, limit),
    )


@router.post("", status_code=status.HTTP_201_CREATED)
def create_technician(
    body: TechnicianCreate,
    actor: CurrentActor,
    uow: UnitOfWorkFactoryDep,
    idempotency_key: IdempotencyKey,
) -> SetupSaved:
    """Also adds the person. No email is sent: inviting them is a separate step."""
    technician, edit = TechnicianInput(**body.given()), Edit(create_only=True)
    return SetupSaved.of(
        UpsertTechnician(uow).execute(actor, technician, edit, idempotency_key=idempotency_key)
    )


# Before "/{technician_id}", which would take "availability" for an ID.
@router.get("/availability")
def list_technician_availability(
    actor: CurrentActor,
    uow: UnitOfWorkFactoryDep,
    q: SearchText = None,
    cursor: str | None = None,
    limit: Limit = 25,
) -> AvailabilityPage:
    """Who works now, and how much work they have. Switched-off technicians are left out."""
    page = Page(after_id=decode_cursor(cursor), limit=limit + 1, text=q)
    rows = ListAvailability(uow).execute(actor, page)
    return AvailabilityPage(
        items=[AvailabilityOut.model_validate(row) for row in rows[:limit]],
        next_cursor=encode_cursor(rows[limit - 1].technician_id) if len(rows) > limit else None,
    )


@router.get("/{technician_id}")
def get_technician(
    technician_id: UUID, actor: CurrentActor, uow: UnitOfWorkFactoryDep
) -> TechnicianDetailsOut:
    return TechnicianDetailsOut.of(GetTechnician(uow).execute(actor, technician_id))


@router.patch("/{technician_id}")
def update_technician(
    technician_id: UUID, body: TechnicianUpdate, actor: CurrentActor, uow: UnitOfWorkFactoryDep
) -> SetupSaved:
    """Returns `409 TECHNICIAN_HAS_OPEN_ASSIGNMENTS` when somebody with open jobs would be
    switched off."""
    edit = Edit(record_id=technician_id, expected_version=body.expected_version, reason=body.reason)
    return SetupSaved.of(
        UpsertTechnician(uow).execute(actor, TechnicianInput(**body.given()), edit)
    )


@router.put("/{technician_id}/skills")
def set_technician_skills(
    technician_id: UUID,
    body: TechnicianSkillsUpdate,
    actor: CurrentActor,
    uow: UnitOfWorkFactoryDep,
) -> SetupSaved:
    skills = [
        TechnicianSkillInput(
            skill_id=skill.skill_id, proficiency=skill.proficiency, valid_until=skill.valid_until
        )
        for skill in body.skills
    ]
    return SetupSaved.of(
        SetTechnicianSkills(uow).execute(
            actor, technician_id, skills, expected_version=body.expected_version
        )
    )


@router.put("/{technician_id}/regions")
def set_technician_regions(
    technician_id: UUID,
    body: TechnicianRegionsUpdate,
    actor: CurrentActor,
    uow: UnitOfWorkFactoryDep,
) -> SetupSaved:
    region_ids = [region.region_id for region in body.regions]
    return SetupSaved.of(
        SetTechnicianRegions(uow).execute(
            actor, technician_id, region_ids, expected_version=body.expected_version
        )
    )


@router.put("/{technician_id}/work-hours")
def set_technician_work_hours(
    technician_id: UUID,
    body: TechnicianWorkHoursUpdate,
    actor: CurrentActor,
    uow: UnitOfWorkFactoryDep,
) -> SetupSaved:
    shifts = [hours.to_shift() for hours in body.work_hours]
    return SetupSaved.of(
        SetTechnicianWorkHours(uow).execute(
            actor, technician_id, shifts, expected_version=body.expected_version
        )
    )


def _time_off(body: TimeOffCreate) -> TimeOffInput:
    return TimeOffInput(period=Period(body.starts_at, body.ends_at), kind=body.kind, note=body.note)


@router.get("/{technician_id}/time-off")
def list_technician_time_off(
    technician_id: UUID,
    actor: CurrentActor,
    uow: UnitOfWorkFactoryDep,
    cursor: str | None = None,
    limit: Limit = 25,
) -> TimeOffPage:
    """The latest first. Cancelled entries stay in the list."""
    page = Page(after_id=decode_cursor(cursor), limit=limit + 1)
    found = ListTechnicianTimeOff(uow).execute(actor, technician_id, page)
    return TimeOffPage.of(found, next_cursor=next_cursor(found.entries, limit), limit=limit)


@router.post("/{technician_id}/time-off", status_code=status.HTTP_201_CREATED)
def add_technician_time_off(
    technician_id: UUID,
    body: TimeOffCreate,
    actor: CurrentActor,
    uow: UnitOfWorkFactoryDep,
    idempotency_key: IdempotencyKey,
) -> TimeOffCreated:
    """Jobs that are already assigned stay with the technician."""
    return TimeOffCreated(
        id=AddTechnicianTimeOff(uow).execute(
            actor, technician_id, _time_off(body), idempotency_key=idempotency_key
        )
    )


@router.delete("/{technician_id}/time-off/{time_off_id}", status_code=status.HTTP_204_NO_CONTENT)
def cancel_technician_time_off(
    technician_id: UUID, time_off_id: UUID, actor: CurrentActor, uow: UnitOfWorkFactoryDep
) -> None:
    """Cancels the entry and keeps it. Cancelling it again changes nothing."""
    CancelTechnicianTimeOff(uow).execute(actor, technician_id, time_off_id)


@own_router.get("")
def list_own_time_off(
    actor: CurrentActor,
    uow: UnitOfWorkFactoryDep,
    cursor: str | None = None,
    limit: Limit = 25,
) -> TimeOffPage:
    """The caller's own time off, the latest first."""
    page = Page(after_id=decode_cursor(cursor), limit=limit + 1)
    found = ListOwnTimeOff(uow).execute(actor, page)
    return TimeOffPage.of(found, next_cursor=next_cursor(found.entries, limit), limit=limit)


@own_router.post("", status_code=status.HTTP_201_CREATED)
def add_own_time_off(
    body: TimeOffCreate,
    actor: CurrentActor,
    uow: UnitOfWorkFactoryDep,
    idempotency_key: IdempotencyKey,
) -> TimeOffCreated:
    """Jobs that are already assigned stay with the technician."""
    return TimeOffCreated(
        id=AddOwnTimeOff(uow).execute(actor, _time_off(body), idempotency_key=idempotency_key)
    )


@own_router.delete("/{time_off_id}", status_code=status.HTTP_204_NO_CONTENT)
def cancel_own_time_off(time_off_id: UUID, actor: CurrentActor, uow: UnitOfWorkFactoryDep) -> None:
    """Cancels the entry and keeps it. Cancelling it again changes nothing."""
    CancelOwnTimeOff(uow).execute(actor, time_off_id)
