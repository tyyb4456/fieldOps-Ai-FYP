"""Technicians: profile, skills, regions, work hours, and time off (Doc 02 §2.29).

Every change here locks the technician's row first. Saving an assignment does the same, so
someone cannot be assigned while they are being switched off or going on leave.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime
from typing import ClassVar
from uuid import UUID

from app.application.context import ActorContext
from app.application.permissions import Permission
from app.application.ports import UnitOfWork
from app.application.setup.common import (
    ANY_CHANGE,
    Change,
    Edit,
    SetupResult,
    SetupUseCase,
    check_links,
    check_version,
    find_existing,
    record_list_change,
    required_text,
    save,
    set_status,
    text,
    unchanged,
)
from app.application.setup.people import clean_email, find_or_add_person, update_person
from app.common.exceptions import (
    ConflictError,
    DuplicateResourceError,
    InvalidInputError,
    InvalidTransitionError,
    NotFoundError,
    TechnicianHasOpenAssignmentsError,
)
from app.common.time_zones import check_time_zone
from app.domain.organizations.enums import StaffRole
from app.domain.technicians.availability import Period, WorkShift, check_work_hours
from app.domain.technicians.eligibility import HeldSkill
from app.domain.technicians.enums import (
    Proficiency,
    TechnicianStatus,
    TimeOffKind,
    TimeOffSource,
)


@dataclass(frozen=True, slots=True, kw_only=True)
class TechnicianInput:
    employee_ref: str
    name: str
    email: str
    phone: str | None = None
    # None: the organization's time zone and default cap.
    time_zone: str | None = None
    max_active_jobs: int | None = None


class UpsertTechnician(SetupUseCase):
    """Also adds the person as ``invited``. They can take jobs after their first sign-in."""

    def execute(
        self, actor: ActorContext, technician: TechnicianInput, edit: Edit = ANY_CHANGE
    ) -> SetupResult:
        actor.require(self.required_permission)
        reference = required_text(technician.employee_ref, "An employee reference")
        email = clean_email(technician.email)
        time_zone = text(technician.time_zone)
        if time_zone is not None:
            check_time_zone(time_zone)
        if technician.max_active_jobs is not None and technician.max_active_jobs < 1:
            raise InvalidInputError("The job limit must be at least 1.")

        with self._open_unit_of_work(actor) as uow:
            table = uow.setup.technicians
            existing = find_existing(table, reference, edit)
            person_changed = False
            warnings: tuple[str, ...] = ()
            if existing is None:
                user_id = self._add_person(uow, technician, email)
            else:
                user_id = UUID(str(existing.values["user_id"]))
                person_changed, warnings = update_person(
                    uow,
                    uow.people.get(user_id),
                    email=email,
                    name=technician.name,
                    phone=technician.phone,
                )
            result = save(
                uow,
                table,
                "technician",
                existing,
                {
                    "user_id": user_id,
                    "employee_ref": reference,
                    "time_zone": time_zone,
                    "max_active_jobs": technician.max_active_jobs,
                },
            )
            uow.commit()
        if person_changed and result.change is Change.UNCHANGED:
            result = replace(result, change=Change.UPDATED)
        return replace(result, warnings=warnings)

    @staticmethod
    def _add_person(uow: UnitOfWork, technician: TechnicianInput, email: str) -> UUID:
        person = find_or_add_person(uow, email=email, name=technician.name, phone=technician.phone)
        role = uow.people.staff_role(person.user_id)
        if role is StaffRole.ADMIN:
            raise ConflictError(
                "This person is an admin here. Change their role first.", code="PERSON_IS_ADMIN"
            )
        if uow.technicians.id_for_user(person.user_id) is not None:
            raise DuplicateResourceError("This person is already a technician here.")
        if role is None:
            uow.people.add_technician_membership(person.user_id)
        return person.user_id


@dataclass(frozen=True, slots=True, kw_only=True)
class TechnicianSkillInput:
    skill_id: UUID
    proficiency: Proficiency
    valid_until: date | None = None


def _skill_facts(skills: Iterable[HeldSkill]) -> dict[str, object]:
    return {
        skill.code: {"proficiency": skill.proficiency, "valid_until": skill.valid_until}
        for skill in skills
    }


class SetTechnicianSkills(SetupUseCase):
    """Replaces the whole list."""

    def execute(
        self,
        actor: ActorContext,
        technician_id: UUID,
        skills: Sequence[TechnicianSkillInput],
        *,
        expected_version: int | None = None,
    ) -> SetupResult:
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            table = uow.setup.technicians
            technician = table.lock(technician_id)
            check_version(technician, expected_version)
            old = uow.technicians.skills(technician_id)
            codes = check_links(
                uow.setup.skills,
                [skill.skill_id for skill in skills],
                already_linked={skill.skill_id for skill in old},
                what="skill",
            )
            new = [
                HeldSkill(s.skill_id, codes[s.skill_id], s.proficiency, s.valid_until)
                for s in skills
            ]
            if set(new) == set(old):
                return unchanged(technician)
            uow.technicians.replace_skills(technician_id, new)
            result = record_list_change(
                uow,
                table,
                "technician",
                technician,
                "skills",
                old=_skill_facts(old),
                new=_skill_facts(new),
            )
            uow.commit()
            return result


class SetTechnicianRegions(SetupUseCase):
    """Replaces the whole list."""

    def execute(
        self,
        actor: ActorContext,
        technician_id: UUID,
        region_ids: Sequence[UUID],
        *,
        expected_version: int | None = None,
    ) -> SetupResult:
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            table = uow.setup.technicians
            technician = table.lock(technician_id)
            check_version(technician, expected_version)
            old = uow.technicians.region_ids(technician_id)
            codes = check_links(uow.setup.regions, region_ids, already_linked=old, what="region")
            if old == set(region_ids):
                return unchanged(technician)
            old_entries = uow.setup.regions.entries(old)
            uow.technicians.replace_regions(technician_id, region_ids)
            result = record_list_change(
                uow,
                table,
                "technician",
                technician,
                "regions",
                old=sorted(entry.code for entry in old_entries.values()),
                new=sorted(codes.values()),
            )
            uow.commit()
            return result


def _plan(shifts: Iterable[WorkShift]) -> list[str]:
    return [f"{shift.weekday} {shift.start:%H:%M}-{shift.end:%H:%M}" for shift in shifts]


class SetTechnicianWorkHours(SetupUseCase):
    """Replaces the whole week."""

    def execute(
        self,
        actor: ActorContext,
        technician_id: UUID,
        shifts: Sequence[WorkShift],
        *,
        expected_version: int | None = None,
    ) -> SetupResult:
        actor.require(self.required_permission)
        new = check_work_hours(shifts)
        with self._open_unit_of_work(actor) as uow:
            table = uow.setup.technicians
            technician = table.lock(technician_id)
            check_version(technician, expected_version)
            old = uow.technicians.work_hours(technician_id)
            if tuple(old) == new:
                return unchanged(technician)
            uow.technicians.replace_work_hours(technician_id, new)
            result = record_list_change(
                uow,
                table,
                "technician",
                technician,
                "work_hours",
                old=_plan(old),
                new=_plan(new),
            )
            uow.commit()
            return result


class DeactivateTechnician(SetupUseCase):
    """No new jobs. Their sign-in is a separate matter (``ChangeMember``)."""

    def execute(
        self,
        actor: ActorContext,
        technician_id: UUID,
        *,
        expected_version: int | None = None,
        reason: str | None = None,
    ) -> SetupResult:
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            technician = uow.setup.technicians.lock(technician_id)
            check_version(technician, expected_version)
            if work_orders := uow.technicians.open_work_orders(technician_id):
                raise TechnicianHasOpenAssignmentsError(details={"work_orders": list(work_orders)})
            result = set_status(
                uow,
                uow.setup.technicians,
                "technician",
                technician,
                TechnicianStatus.INACTIVE,
                action="deactivated",
                reason=reason,
            )
            uow.commit()
            return result


class ReactivateTechnician(SetupUseCase):
    def execute(
        self,
        actor: ActorContext,
        technician_id: UUID,
        *,
        expected_version: int | None = None,
        reason: str | None = None,
    ) -> SetupResult:
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            technician = uow.setup.technicians.lock(technician_id)
            check_version(technician, expected_version)
            result = set_status(
                uow,
                uow.setup.technicians,
                "technician",
                technician,
                TechnicianStatus.ACTIVE,
                action="reactivated",
                reason=reason,
            )
            uow.commit()
            return result


@dataclass(frozen=True, slots=True, kw_only=True)
class TimeOffInput:
    period: Period
    kind: TimeOffKind
    note: str | None = None


def _add_time_off(
    uow: UnitOfWork,
    actor: ActorContext,
    technician_id: UUID,
    time_off: TimeOffInput,
    *,
    source: TimeOffSource,
    idempotency_key: str,
) -> UUID:
    """Jobs that are already assigned stay. An admin decides what happens to them."""
    operation = "technician_time_off.add"
    earlier = uow.idempotency.begin(
        operation=operation,
        key=idempotency_key,
        request={
            "technician_id": technician_id,
            "starts_at": time_off.period.start.astimezone(UTC),
            "ends_at": time_off.period.end.astimezone(UTC),
            "kind": time_off.kind,
            "note": time_off.note,
        },
    )
    if earlier is not None and earlier.resource_id is not None:
        return earlier.resource_id
    uow.setup.technicians.lock(technician_id)
    time_off_id = uow.technicians.add_time_off(
        technician_id,
        period=time_off.period,
        kind=time_off.kind,
        note=text(time_off.note),
        source=source,
        created_by_user_id=actor.user_id,
    )
    uow.audit.record(
        action="technician.time_off_added",
        resource_type="technician",
        resource_id=technician_id,
        # The note can be private, so it is not copied here.
        changes={
            "time_off_id": time_off_id,
            "starts_at": time_off.period.start,
            "ends_at": time_off.period.end,
            "kind": time_off.kind,
        },
    )
    uow.idempotency.complete(
        operation=operation, key=idempotency_key, resource_id=time_off_id, result={}
    )
    return time_off_id


def _cancel_time_off(uow: UnitOfWork, technician_id: UUID, time_off_id: UUID) -> None:
    now = datetime.now(UTC)
    uow.setup.technicians.lock(technician_id)
    entry = next((e for e in uow.technicians.time_off(technician_id) if e.id == time_off_id), None)
    if entry is None:
        raise NotFoundError()
    if entry.cancelled_at is not None:
        return
    if entry.period.end <= now:
        raise InvalidTransitionError("This time off is already over.")
    uow.technicians.cancel_time_off(time_off_id, now=now)
    uow.audit.record(
        action="technician.time_off_cancelled",
        resource_type="technician",
        resource_id=technician_id,
        changes={"time_off_id": time_off_id},
    )


def _own_profile(uow: UnitOfWork, actor: ActorContext) -> UUID:
    technician_id = None if actor.user_id is None else uow.technicians.id_for_user(actor.user_id)
    if technician_id is None:
        raise NotFoundError()
    return technician_id


class AddTechnicianTimeOff(SetupUseCase):
    def execute(
        self,
        actor: ActorContext,
        technician_id: UUID,
        time_off: TimeOffInput,
        *,
        idempotency_key: str,
    ) -> UUID:
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            time_off_id = _add_time_off(
                uow,
                actor,
                technician_id,
                time_off,
                source=TimeOffSource.ADMIN,
                idempotency_key=idempotency_key,
            )
            uow.commit()
            return time_off_id


class CancelTechnicianTimeOff(SetupUseCase):
    def execute(self, actor: ActorContext, technician_id: UUID, time_off_id: UUID) -> None:
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            _cancel_time_off(uow, technician_id, time_off_id)
            uow.commit()


class AddOwnTimeOff(SetupUseCase):
    """For technicians. The profile comes from the signed-in person, never from the request."""

    required_permission: ClassVar[Permission] = Permission.AVAILABILITY_UPDATE_OWN

    def execute(self, actor: ActorContext, time_off: TimeOffInput, *, idempotency_key: str) -> UUID:
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            time_off_id = _add_time_off(
                uow,
                actor,
                _own_profile(uow, actor),
                time_off,
                source=TimeOffSource.TECHNICIAN,
                idempotency_key=idempotency_key,
            )
            uow.commit()
            return time_off_id


class CancelOwnTimeOff(SetupUseCase):
    """For technicians, on their own profile."""

    required_permission: ClassVar[Permission] = Permission.AVAILABILITY_UPDATE_OWN

    def execute(self, actor: ActorContext, time_off_id: UUID) -> None:
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            _cancel_time_off(uow, _own_profile(uow, actor), time_off_id)
            uow.commit()
