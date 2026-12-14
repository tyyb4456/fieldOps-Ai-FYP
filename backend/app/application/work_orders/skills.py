"""Which skills one job needs (Doc 09 §26.9)."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import ClassVar
from uuid import UUID

from app.application.context import ActorContext
from app.application.permissions import Permission
from app.application.ports import UnitOfWork, UnitOfWorkFactory
from app.application.setup.common import check_links
from app.application.work_orders.ports import WorkOrderRecord
from app.application.work_orders.technician import check_work_order_version
from app.common.exceptions import WorkOrderStateError
from app.domain.assets.enums import SkillRequirement
from app.domain.technicians.eligibility import JobSkill
from app.domain.work_orders.rules import can_edit_required_skills


@dataclass(frozen=True, slots=True, kw_only=True)
class RequiredSkills:
    work_order_id: UUID
    # The version of the work order.
    version: int
    skills: Sequence[JobSkill]


def _read(uow: UnitOfWork, work_order: WorkOrderRecord) -> RequiredSkills:
    return RequiredSkills(
        work_order_id=work_order.id,
        version=work_order.version,
        skills=uow.work.required_skills(work_order.id),
    )


class GetWorkOrderRequiredSkills:
    required_permission: ClassVar[Permission] = Permission.WORK_ORDER_READ_ALL

    def __init__(self, open_unit_of_work: UnitOfWorkFactory) -> None:
        self._open_unit_of_work = open_unit_of_work

    def execute(self, actor: ActorContext, work_order_id: UUID) -> RequiredSkills:
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            return _read(uow, uow.work.get(work_order_id))


@dataclass(frozen=True, slots=True)
class RequiredSkillInput:
    skill_id: UUID
    requirement: SkillRequirement


class SetWorkOrderRequiredSkills:
    """Replaces the whole list, until a technician is assigned. The assignment review shows
    the new result the next time it is read."""

    required_permission: ClassVar[Permission] = Permission.ASSIGNMENT_PROPOSE

    def __init__(self, open_unit_of_work: UnitOfWorkFactory) -> None:
        self._open_unit_of_work = open_unit_of_work

    def execute(
        self,
        actor: ActorContext,
        work_order_id: UUID,
        skills: Sequence[RequiredSkillInput],
        *,
        expected_version: int,
    ) -> RequiredSkills:
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            # The complaint first, as everywhere: an approval waits, or this one does.
            uow.lifecycle.get(uow.work.get(work_order_id).complaint_id, lock=True)
            work_order = uow.work.get(work_order_id, lock=True)
            check_work_order_version(work_order, expected_version)
            if not can_edit_required_skills(work_order.status):
                raise WorkOrderStateError(details={"current_status": work_order.status})
            current = uow.work.required_skills(work_order_id)
            old = {skill.skill_id: skill.requirement for skill in current}
            codes = check_links(
                uow.setup.skills,
                [skill.skill_id for skill in skills],
                already_linked=old.keys(),
                what="skill",
                field="skills",
            )
            new = {skill.skill_id: skill.requirement for skill in skills}
            if new == old:
                return _read(uow, work_order)
            changed = uow.work.replace_required_skills(work_order_id, new)
            uow.audit.record(
                action="work_order.required_skills_changed",
                resource_type="work_order",
                resource_id=work_order_id,
                changes={
                    "old": {skill.code: skill.requirement for skill in current},
                    "new": {codes[skill_id]: value for skill_id, value in new.items()},
                },
            )
            result = _read(uow, changed)
            uow.commit()
            return result
