"""Complaints and work orders, limited to what the actor may see (Doc 04 §7, Doc 11 §4.4).

Every read starts at ``query()``, so a list and a lookup by ID follow the same rule, and
a record the actor may not see looks the same as one that does not exist. Use cases that
act for a person read through these, not through ``SqlUnitOfWork.repository``.
"""

from typing import override

from sqlalchemy import ColumnElement, Select, false, or_, select
from sqlalchemy.orm import Session

from app.application.context import ActorContext
from app.application.permissions import ALL_COMPLAINTS, Permission
from app.domain.work_orders.enums import AssignmentStatus
from app.infrastructure.database.models import (
    Complaint,
    TechnicianAssignment,
    TechnicianProfile,
    WorkOrder,
)
from app.infrastructure.repositories.base import TenantRepository

# A proposal gives no access, and neither does an assignment that was rejected or cancelled.
_ASSIGNED = (AssignmentStatus.APPROVED, AssignmentStatus.ACTIVE, AssignmentStatus.COMPLETED)


def assigned_to(actor: ActorContext) -> ColumnElement[bool]:
    """Work orders this person is, or was until completion, assigned to."""
    return WorkOrder.id.in_(
        select(TechnicianAssignment.work_order_id)
        .join(TechnicianProfile, TechnicianProfile.id == TechnicianAssignment.technician_profile_id)
        .where(
            TechnicianProfile.organization_id == actor.organization_id,
            TechnicianProfile.user_id == actor.user_id,
            TechnicianAssignment.organization_id == actor.organization_id,
            TechnicianAssignment.status.in_(_ASSIGNED),
        )
    )


class ComplaintRepository(TenantRepository[Complaint]):
    def __init__(self, session: Session, actor: ActorContext) -> None:
        super().__init__(Complaint, session, actor.organization_id)
        self._actor = actor

    @override
    def query(self) -> Select[Complaint]:
        allowed: list[ColumnElement[bool]] = [false()]
        if ALL_COMPLAINTS & self._actor.permissions:
            return super().query()
        if Permission.COMPLAINT_READ_OWN in self._actor.permissions:
            allowed.append(Complaint.customer_account_id.in_(self._actor.account_ids))
        if Permission.COMPLAINT_READ_ASSIGNED in self._actor.permissions:
            allowed.append(
                Complaint.id.in_(
                    select(WorkOrder.complaint_id).where(
                        WorkOrder.organization_id == self._actor.organization_id,
                        assigned_to(self._actor),
                    )
                )
            )
        return super().query().where(or_(*allowed))


class WorkOrderRepository(TenantRepository[WorkOrder]):
    def __init__(self, session: Session, actor: ActorContext) -> None:
        super().__init__(WorkOrder, session, actor.organization_id)
        self._actor = actor

    @override
    def query(self) -> Select[WorkOrder]:
        if {
            Permission.WORK_ORDER_READ_ALL,
            Permission.LIFECYCLE_ADVANCE,
        } & self._actor.permissions:
            return super().query()
        if Permission.WORK_ORDER_READ_ASSIGNED in self._actor.permissions:
            return super().query().where(assigned_to(self._actor))
        return super().query().where(false())
