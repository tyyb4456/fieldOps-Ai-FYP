"""What technicians can do, where, and when, and how much work they have."""

from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.application.setup.ports import TimeOffEntry
from app.common.exceptions import NotFoundError
from app.domain.organizations.enums import MembershipStatus, StaffRole, UserStatus
from app.domain.organizations.settings import OrganizationSettings
from app.domain.technicians.availability import Period, WorkShift
from app.domain.technicians.eligibility import HeldSkill, TechnicianFacts
from app.domain.technicians.enums import TechnicianStatus, TimeOffKind, TimeOffSource
from app.domain.work_orders.enums import AssignmentStatus
from app.infrastructure.database.models import (
    Organization,
    OrganizationMember,
    Skill,
    TechnicianAssignment,
    TechnicianProfile,
    TechnicianRegion,
    TechnicianSkill,
    TechnicianTimeOff,
    TechnicianWorkHours,
    User,
    WorkOrder,
)

# Assignments that count as work (Doc 03 §4.17). A proposal reserves nobody.
OPEN_ASSIGNMENTS = (AssignmentStatus.APPROVED, AssignmentStatus.ACTIVE)


class SqlTechnicianRepository:
    """Implements ``app.application.setup.ports.TechnicianRepository``."""

    def __init__(self, session: Session, organization_id: UUID) -> None:
        self._session = session
        self._organization_id = organization_id

    def facts(
        self, *, now: datetime, technician_ids: Iterable[UUID] | None = None
    ) -> Sequence[TechnicianFacts]:
        organization = self._session.get_one(Organization, self._organization_id)
        default_cap = OrganizationSettings.read(organization.settings).default_max_active_jobs

        people = (
            select(TechnicianProfile, User, OrganizationMember)
            .join(User, User.id == TechnicianProfile.user_id)
            .outerjoin(
                OrganizationMember,
                (OrganizationMember.user_id == TechnicianProfile.user_id)
                & (OrganizationMember.organization_id == TechnicianProfile.organization_id),
            )
            .where(TechnicianProfile.organization_id == self._organization_id)
            .execution_options(populate_existing=True)
        )
        if technician_ids is not None:
            people = people.where(TechnicianProfile.id.in_(list(technician_ids)))
        found = self._session.execute(people).all()
        ids = [profile.id for profile, _, _ in found]

        skills: dict[UUID, list[HeldSkill]] = {}
        for technician_id, skill in self._held_skills(ids):
            skills.setdefault(technician_id, []).append(skill)
        regions: dict[UUID, set[UUID]] = {}
        for region in self._links(TechnicianRegion, ids):
            regions.setdefault(region.technician_profile_id, set()).add(region.service_region_id)
        shifts: dict[UUID, list[WorkShift]] = {}
        for hours in self._links(TechnicianWorkHours, ids):
            shifts.setdefault(hours.technician_profile_id, []).append(_shift(hours))
        absences: dict[UUID, list[Period]] = {}
        for absence in self._links(
            TechnicianTimeOff,
            ids,
            TechnicianTimeOff.cancelled_at.is_(None),
            TechnicianTimeOff.ends_at > now,
        ):
            absences.setdefault(absence.technician_profile_id, []).append(
                Period(absence.starts_at, absence.ends_at)
            )
        open_jobs = {
            technician_id: count
            for technician_id, count in self._session.execute(
                select(TechnicianAssignment.technician_profile_id, func.count())
                .where(
                    TechnicianAssignment.organization_id == self._organization_id,
                    TechnicianAssignment.technician_profile_id.in_(ids),
                    TechnicianAssignment.status.in_(OPEN_ASSIGNMENTS),
                )
                .group_by(TechnicianAssignment.technician_profile_id)
            )
        }
        return [
            TechnicianFacts(
                technician_id=profile.id,
                name=user.display_name,
                profile_is_active=profile.status is TechnicianStatus.ACTIVE,
                account_is_active=user.status is UserStatus.ACTIVE
                and member is not None
                and member.role is StaffRole.TECHNICIAN
                and member.status is MembershipStatus.ACTIVE,
                time_zone=profile.time_zone or organization.time_zone,
                skills=tuple(skills.get(profile.id, ())),
                region_ids=frozenset(regions.get(profile.id, ())),
                shifts=tuple(sorted(shifts.get(profile.id, ()))),
                time_off=tuple(absences.get(profile.id, ())),
                open_jobs=open_jobs.get(profile.id, 0),
                max_active_jobs=profile.max_active_jobs or default_cap,
            )
            for profile, user, member in found
        ]

    def lock_for_assignment(self, technician_id: UUID) -> None:
        # Other changes to a technician, and other assignments, lock the same row.
        locked = self._session.execute(
            select(TechnicianProfile.id)
            .where(
                TechnicianProfile.organization_id == self._organization_id,
                TechnicianProfile.id == technician_id,
            )
            .with_for_update()
        ).one_or_none()
        if locked is None:
            raise NotFoundError()
        # Changes to memberships lock the organization (``SqlMemberRepository.lock``). Sharing
        # that lock keeps them out, but not other assignments.
        self._session.execute(
            select(Organization.id)
            .where(Organization.id == self._organization_id)
            .with_for_update(read=True)
        )

    def id_for_user(self, user_id: UUID) -> UUID | None:
        return self._session.scalars(
            select(TechnicianProfile.id).where(
                TechnicianProfile.organization_id == self._organization_id,
                TechnicianProfile.user_id == user_id,
            )
        ).one_or_none()

    def open_work_orders(self, technician_id: UUID) -> Sequence[str]:
        return self._session.scalars(
            select(WorkOrder.reference)
            .join(TechnicianAssignment, TechnicianAssignment.work_order_id == WorkOrder.id)
            .where(
                WorkOrder.organization_id == self._organization_id,
                TechnicianAssignment.technician_profile_id == technician_id,
                TechnicianAssignment.status.in_(OPEN_ASSIGNMENTS),
            )
            .order_by(WorkOrder.reference)
        ).all()

    def skills(self, technician_id: UUID) -> Sequence[HeldSkill]:
        return [skill for _, skill in self._held_skills([technician_id])]

    def replace_skills(self, technician_id: UUID, skills: Sequence[HeldSkill]) -> None:
        self._replace(
            TechnicianSkill,
            technician_id,
            [
                {
                    "skill_id": skill.skill_id,
                    "proficiency": skill.proficiency,
                    "valid_until": skill.valid_until,
                }
                for skill in skills
            ],
        )

    def region_ids(self, technician_id: UUID) -> frozenset[UUID]:
        return frozenset(
            row.service_region_id for row in self._links(TechnicianRegion, [technician_id])
        )

    def replace_regions(self, technician_id: UUID, region_ids: Iterable[UUID]) -> None:
        self._replace(
            TechnicianRegion,
            technician_id,
            [{"service_region_id": region_id} for region_id in region_ids],
        )

    def work_hours(self, technician_id: UUID) -> Sequence[WorkShift]:
        return sorted(_shift(row) for row in self._links(TechnicianWorkHours, [technician_id]))

    def replace_work_hours(self, technician_id: UUID, shifts: Sequence[WorkShift]) -> None:
        self._replace(
            TechnicianWorkHours,
            technician_id,
            [
                {"weekday": shift.weekday, "start_time": shift.start, "end_time": shift.end}
                for shift in shifts
            ],
        )

    def time_off(self, technician_id: UUID) -> Sequence[TimeOffEntry]:
        return [
            TimeOffEntry(
                id=row.id,
                period=Period(row.starts_at, row.ends_at),
                kind=row.kind,
                source=row.source,
                cancelled_at=row.cancelled_at,
            )
            for row in self._links(TechnicianTimeOff, [technician_id])
        ]

    def add_time_off(
        self,
        technician_id: UUID,
        *,
        period: Period,
        kind: TimeOffKind,
        note: str | None,
        source: TimeOffSource,
        created_by_user_id: UUID | None,
    ) -> UUID:
        row = TechnicianTimeOff(
            organization_id=self._organization_id,
            technician_profile_id=technician_id,
            starts_at=period.start,
            ends_at=period.end,
            kind=kind,
            note=note,
            source=source,
            created_by_user_id=created_by_user_id,
        )
        self._session.add(row)
        self._session.flush()
        return row.id

    def cancel_time_off(self, time_off_id: UUID, *, now: datetime) -> None:
        self._session.get_one(TechnicianTimeOff, time_off_id).cancelled_at = now
        self._session.flush()

    def _held_skills(self, technician_ids: Sequence[UUID]) -> list[tuple[UUID, HeldSkill]]:
        rows = self._session.execute(
            select(TechnicianSkill, Skill.code)
            .join(Skill, Skill.id == TechnicianSkill.skill_id)
            .where(
                TechnicianSkill.organization_id == self._organization_id,
                TechnicianSkill.technician_profile_id.in_(technician_ids),
            )
            .order_by(Skill.code)
        )
        return [
            (
                row.technician_profile_id,
                HeldSkill(row.skill_id, code, row.proficiency, row.valid_until),
            )
            for row, code in rows
        ]

    def _links(self, model: type[Any], technician_ids: Sequence[UUID], *filters: Any) -> list[Any]:
        return list(
            self._session.scalars(
                select(model).where(
                    model.organization_id == self._organization_id,
                    model.technician_profile_id.in_(technician_ids),
                    *filters,
                )
            )
        )

    def _replace(
        self, model: type[Any], technician_id: UUID, rows: Iterable[Mapping[str, object]]
    ) -> None:
        self._session.execute(
            delete(model).where(
                model.organization_id == self._organization_id,
                model.technician_profile_id == technician_id,
            )
        )
        self._session.add_all(
            model(organization_id=self._organization_id, technician_profile_id=technician_id, **row)
            for row in rows
        )
        self._session.flush()


def _shift(row: TechnicianWorkHours) -> WorkShift:
    return WorkShift(row.weekday, row.start_time, row.end_time)
