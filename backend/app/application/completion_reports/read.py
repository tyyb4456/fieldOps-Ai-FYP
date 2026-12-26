"""What was done, for the customer, and for the admin who wants to see what the customer sees."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import ClassVar
from uuid import UUID

from app.application.completion_reports.ports import CompletionReportRecord
from app.application.context import ActorContext
from app.application.evidence.ports import EvidenceRecord
from app.application.permissions import Permission
from app.application.ports import UnitOfWorkFactory
from app.common.exceptions import NotFoundError


@dataclass(frozen=True, slots=True, kw_only=True)
class CompletionReportView:
    report: CompletionReportRecord
    files: Sequence[EvidenceRecord]


class ListCompletionReports:
    """Technicians have the report that they wrote themselves."""

    required_permission: ClassVar[frozenset[Permission]] = frozenset(
        {Permission.COMPLAINT_READ_OWN, Permission.COMPLAINT_READ_ALL}
    )

    def __init__(self, open_unit_of_work: UnitOfWorkFactory) -> None:
        self._open_unit_of_work = open_unit_of_work

    def execute(self, actor: ActorContext, complaint_id: UUID) -> Sequence[CompletionReportView]:
        actor.require_any(self.required_permission)
        sees_all = Permission.COMPLAINT_READ_ALL in actor.permissions
        with self._open_unit_of_work(actor) as uow:
            complaint = uow.lifecycle.get(complaint_id)
            # Somebody can be a customer here and the technician of another customer's job.
            if not sees_all and complaint.customer_account_id not in actor.account_ids:
                raise NotFoundError()
            reports = uow.completion_reports.for_complaint(complaint_id, only_finished=not sees_all)
            files = uow.evidence.for_complaint(complaint_id) if reports else ()
            return [
                CompletionReportView(
                    report=report, files=[file for file in files if file.id in report.evidence_ids]
                )
                for report in reports
            ]
