"""The report for the customer, saved when an admin accepts the technician's report (ADR 0015)."""

from collections.abc import Sequence
from uuid import UUID

from app.application.complaints.ports import ComplaintRecord
from app.application.completion_reports.ports import NewCompletionReport
from app.application.evidence.ports import EvidenceRecord
from app.application.ports import UnitOfWork
from app.application.work_orders.ports import SubmissionRecord
from app.common.exceptions import InvalidInputError
from app.domain.evidence.enums import EvidenceStatus
from app.domain.organizations.enums import Role
from app.domain.work_orders.customer_report import GENERATOR, ReportChoices, customer_lines


def shareable_files(
    uow: UnitOfWork, complaint_id: UUID, work_order_id: UUID
) -> Sequence[EvidenceRecord]:
    """What technicians added to this job and what can be opened, the oldest first. Customers
    see their own files anyway."""
    return [
        file
        for file in uow.evidence.for_complaint(complaint_id)
        if file.work_order_id == work_order_id
        and file.submitted_role is Role.TECHNICIAN
        and file.status is EvidenceStatus.AVAILABLE
    ]


def save_completion_report(
    uow: UnitOfWork,
    complaint: ComplaintRecord,
    submission: SubmissionRecord,
    *,
    review_id: UUID,
    choices: ReportChoices,
) -> UUID:
    """In the transaction of the decision, so an accepted report always has one. Raises
    ``InvalidInputError`` for a line or a file that cannot be chosen."""
    lines = customer_lines(submission.content, choices)
    files = [
        file.id
        for file in shareable_files(uow, complaint.id, submission.work_order_id)
        if file.id in choices.file_ids
    ]
    if len(files) != len(choices.file_ids):
        raise InvalidInputError(
            "This file cannot be shown to the customer.",
            details={"field": "customer_report.file_ids"},
        )
    return uow.completion_reports.add(
        NewCompletionReport(
            complaint_id=complaint.id,
            work_order_id=submission.work_order_id,
            completion_submission_id=submission.id,
            approval_request_id=review_id,
            generator=GENERATOR,
            reference=complaint.reference,
            equipment=None
            if complaint.asset_id is None
            else uow.lifecycle.asset_summary(complaint.asset_id),
            lines=lines,
            choices=choices.lines(),
            evidence_ids=files,
        )
    )
