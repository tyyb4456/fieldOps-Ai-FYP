"""What a report starts with, and what it still needs (Doc 03 §4.12, ADR 0013)."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import ClassVar
from uuid import UUID

from app.application.context import ActorContext
from app.application.permissions import Permission
from app.application.ports import UnitOfWorkFactory
from app.application.work_orders.ports import SubmissionRecord, WorkUpdateRecord
from app.common.exceptions import NotFoundError, WorkOrderStateError
from app.domain.work_orders.completion import (
    CompletionContent,
    Recorded,
    missing_fields,
    with_recorded,
)
from app.domain.work_orders.rules import WORK_UNDER_WAY


@dataclass(frozen=True, slots=True, kw_only=True)
class CompletionReadiness:
    # Only what was written down or reported before. The technician reads and sends it.
    starts_with: CompletionContent
    # Empty: with this content, the report is complete.
    missing_fields: Sequence[str]


def readiness_of(
    updates: Sequence[WorkUpdateRecord], reports: Sequence[SubmissionRecord]
) -> CompletionReadiness:
    """The last report, and what was written down since. Also from an earlier technician,
    because the report is about the job."""
    last = reports[-1] if reports else None
    content = with_recorded(
        CompletionContent() if last is None else last.content,
        [
            Recorded(
                update_type=one.update_type,
                description=one.description,
                value=one.value,
                unit=one.unit,
            )
            for one in updates
            if last is None or one.created_at > last.created_at
        ],
    )
    return CompletionReadiness(starts_with=content, missing_fields=missing_fields(content))


class GetCompletionReadiness:
    """For the technician who has the job now, while the work is under way. It changes and
    decides nothing: ``SubmitCompletion`` checks what is sent."""

    required_permission: ClassVar[Permission] = Permission.WORK_ORDER_UPDATE_ASSIGNED

    def __init__(self, open_unit_of_work: UnitOfWorkFactory) -> None:
        self._open_unit_of_work = open_unit_of_work

    def execute(self, actor: ActorContext, work_order_id: UUID) -> CompletionReadiness:
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            work_order = uow.work.get(work_order_id)
            assignment = uow.work.open_assignment(work_order_id)
            if assignment is None or assignment.technician_user_id != actor.user_id:
                raise NotFoundError()
            if work_order.status not in WORK_UNDER_WAY:
                raise WorkOrderStateError(details={"current_status": work_order.status})
            return readiness_of(
                uow.work.updates(work_order_id), uow.work.submissions(work_order_id)
            )
