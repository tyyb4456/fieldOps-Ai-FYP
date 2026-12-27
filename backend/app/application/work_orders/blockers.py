"""A technician cannot go on (ADR 0013, decisions 3 to 5).

A blocker is no status: the lifecycle does not move, and no event goes out. Admins are
notified, and see it in their lists and on the job. A release, a complete report, and a cancellation
end it too, each in its own use case.
"""

from typing import ClassVar
from uuid import UUID

from app.application.context import ActorContext
from app.application.notifications.notify import notify_blocker
from app.application.permissions import Permission
from app.application.ports import UnitOfWork, UnitOfWorkFactory
from app.application.work_orders.ports import BlockerRecord
from app.application.work_orders.technician import lock_own_work
from app.common.exceptions import (
    AlreadyBlockedError,
    BlockerNotOpenError,
    NotFoundError,
    WorkOrderStateError,
)
from app.domain.work_orders.enums import BlockerEnd, BlockerReason
from app.domain.work_orders.rules import CAN_BE_BLOCKED, check_blocker


def _find(uow: UnitOfWork, work_order_id: UUID, blocker_id: UUID | None) -> BlockerRecord:
    for blocker in uow.work.blockers(work_order_id):
        if blocker.id == blocker_id:
            return blocker
    raise NotFoundError()


class ReportBlocker:
    required_permission: ClassVar[Permission] = Permission.WORK_ORDER_UPDATE_ASSIGNED
    _operation = "work_order.report_blocker"

    def __init__(self, open_unit_of_work: UnitOfWorkFactory) -> None:
        self._open_unit_of_work = open_unit_of_work

    def execute(
        self,
        actor: ActorContext,
        work_order_id: UUID,
        *,
        reason: BlockerReason,
        description: str,
        idempotency_key: str,
    ) -> BlockerRecord:
        actor.require(self.required_permission)
        description = check_blocker(description)
        with self._open_unit_of_work(actor) as uow:
            stored = uow.idempotency.begin(
                operation=self._operation,
                key=idempotency_key,
                request={
                    "work_order_id": work_order_id,
                    "reason": reason,
                    "description": description,
                },
            )
            if stored is not None:
                # Through the visibility rule: a released technician reads nothing here.
                uow.work.get(work_order_id)
                return _find(uow, work_order_id, stored.resource_id)
            blocker = self.report_in(
                uow, actor, work_order_id, reason=reason, description=description
            )
            uow.idempotency.complete(
                operation=self._operation, key=idempotency_key, resource_id=blocker.id, result={}
            )
            uow.commit()
            return blocker

    def report_in(
        self,
        uow: UnitOfWork,
        actor: ActorContext,
        work_order_id: UUID,
        *,
        reason: BlockerReason,
        description: str,
    ) -> BlockerRecord:
        """In the transaction of the caller, for the screen and for a card in a chat."""
        actor.require(self.required_permission)
        description = check_blocker(description)
        work = lock_own_work(uow, actor, work_order_id)
        if work.work_order.status not in CAN_BE_BLOCKED:
            raise WorkOrderStateError(details={"current_status": work.work_order.status})
        # Two at the same time wait for each other at the lock.
        if uow.work.open_blocker(work_order_id) is not None:
            raise AlreadyBlockedError()
        blocker = uow.work.add_blocker(work_order_id, reason, description)
        notify_blocker(uow, blocker, complaint_id=work.complaint.id, work_order_id=work_order_id)
        uow.audit.record(
            action="work_order.blocker_reported",
            resource_type="work_order",
            resource_id=work_order_id,
            # Not the text: it may be about people (Doc 03 §12).
            changes={
                "complaint_id": work.complaint.id,
                "blocker_id": blocker.id,
                "reason": reason,
            },
        )
        return blocker


class EndBlocker:
    """The technician can go on. They name the blocker that they saw, so an old screen never
    ends a newer one."""

    required_permission: ClassVar[Permission] = Permission.WORK_ORDER_UPDATE_ASSIGNED
    _operation = "work_order.end_blocker"

    def __init__(self, open_unit_of_work: UnitOfWorkFactory) -> None:
        self._open_unit_of_work = open_unit_of_work

    def execute(
        self,
        actor: ActorContext,
        work_order_id: UUID,
        blocker_id: UUID,
        *,
        idempotency_key: str,
    ) -> BlockerRecord:
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            stored = uow.idempotency.begin(
                operation=self._operation,
                key=idempotency_key,
                request={"work_order_id": work_order_id, "blocker_id": blocker_id},
            )
            if stored is not None:
                uow.work.get(work_order_id)
                return _find(uow, work_order_id, stored.resource_id)
            work = lock_own_work(uow, actor, work_order_id)
            if _find(uow, work_order_id, blocker_id).ended_at is not None:
                raise BlockerNotOpenError()
            ended = uow.work.end_blocker(work_order_id, BlockerEnd.BY_TECHNICIAN)
            if ended is None:
                raise BlockerNotOpenError()
            uow.audit.record(
                action="work_order.blocker_ended",
                resource_type="work_order",
                resource_id=work_order_id,
                changes={
                    "complaint_id": work.complaint.id,
                    "blocker_id": blocker_id,
                    "how": ended.ended_how,
                },
            )
            uow.idempotency.complete(
                operation=self._operation, key=idempotency_key, resource_id=blocker_id, result={}
            )
            uow.commit()
            return ended
