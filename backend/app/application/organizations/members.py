"""Staff memberships: who is in the organization, and with which role (Doc 04 §12)."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import ClassVar
from uuid import UUID

from app.application.context import ActorContext
from app.application.organizations.ports import Member
from app.application.permissions import Permission
from app.application.ports import UnitOfWorkFactory
from app.common.exceptions import (
    InvalidTransitionError,
    LastActiveAdminError,
    StaleVersionError,
    TechnicianHasOpenAssignmentsError,
)
from app.domain.organizations.enums import MembershipStatus, StaffRole
from app.domain.organizations.rules import is_active_admin, is_active_technician


class ListMembers:
    required_permission: ClassVar[Permission] = Permission.USER_MANAGE

    def __init__(self, open_unit_of_work: UnitOfWorkFactory) -> None:
        self._open_unit_of_work = open_unit_of_work

    def execute(
        self, actor: ActorContext, *, after_id: UUID | None, limit: int
    ) -> Sequence[Member]:
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            return uow.members.list(after_id=after_id, limit=limit)


@dataclass(frozen=True, slots=True, kw_only=True)
class MemberChange:
    expected_version: int
    reason: str
    # None keeps the current value.
    role: StaffRole | None = None
    status: MembershipStatus | None = None


class ChangeMember:
    """Change a role, or switch access to this organization off and on.

    It never touches ``users.status``: that would lock the person out of every organization,
    and an admin only decides about their own. It takes effect on the person's next request.
    """

    required_permission: ClassVar[Permission] = Permission.USER_MANAGE

    def __init__(self, open_unit_of_work: UnitOfWorkFactory) -> None:
        self._open_unit_of_work = open_unit_of_work

    def execute(self, actor: ActorContext, member_id: UUID, change: MemberChange) -> Member:
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            member = uow.members.lock(member_id)
            if member.version != change.expected_version:
                raise StaleVersionError(details={"current_version": member.version})

            role = change.role or member.role
            status = change.status or member.status
            if (role, status) == (member.role, member.status):
                return member
            if MembershipStatus.INVITED in (member.status, status):
                # Only the invited person can end this state, by signing in.
                raise InvalidTransitionError(details={"current_status": member.status})

            if (
                is_active_admin(member.role, member.status)
                and not is_active_admin(role, status)
                and not uow.members.has_other_active_admin(member_id)
            ):
                raise LastActiveAdminError()
            if is_active_technician(member.role, member.status) and not is_active_technician(
                role, status
            ):
                work_orders = uow.members.open_work_orders(member_id)
                if work_orders:
                    raise TechnicianHasOpenAssignmentsError(
                        details={"work_orders": list(work_orders)}
                    )

            updated = uow.members.update(member_id, role=role, status=status)
            for field, old, new in (
                ("role", member.role, role),
                ("status", member.status, status),
            ):
                if old != new:
                    uow.audit.record(
                        action=f"member.{field}_changed",
                        resource_type="organization_member",
                        resource_id=member_id,
                        reason=change.reason,
                        changes={"user_id": member.user_id, field: {"old": old, "new": new}},
                    )
            uow.commit()
            return updated
