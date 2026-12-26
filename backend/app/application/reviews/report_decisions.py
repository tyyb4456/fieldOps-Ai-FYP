"""An admin's answer to a technician's report (Doc 03 §4.12, ADR 0006 decision 3)."""

from typing import ClassVar

from app.application.completion_reports.save import save_completion_report
from app.application.context import ActorContext
from app.application.information_requests.ask import ask
from app.application.information_requests.ports import NewInformationRequest
from app.application.lifecycle import move_complaint, move_work_order
from app.application.permissions import Permission
from app.application.ports import UnitOfWork
from app.application.reviews.decisions import (
    DecisionResult,
    OpenReview,
    OrdinaryDecision,
)
from app.application.work_orders.ports import SubmissionRecord
from app.common.exceptions import ReportNotFixedError
from app.domain.approvals.enums import ApprovalStatus, ApprovalType, DecisionOutcome
from app.domain.complaints.enums import ComplaintStatus
from app.domain.information_requests.enums import (
    InformationRequestKind,
    InformationRequestSource,
)
from app.domain.lifecycle import Condition, Operation, Party
from app.domain.organizations.enums import Role
from app.domain.work_orders.completion import CORRECTION_FIELDS
from app.domain.work_orders.customer_report import ReportChoices
from app.domain.work_orders.enums import CompletionOutcome, WorkOrderStatus


class _ReportDecision(OrdinaryDecision):
    required_permission: ClassVar[Permission] = Permission.REPORT_REVIEW
    _approval_type = ApprovalType.REPORT_REVIEW

    def _submission(self, uow: UnitOfWork, open_: OpenReview) -> SubmissionRecord:
        if open_.review.completion_submission_id is None:
            raise RuntimeError("a report review always has a report")
        return uow.work.submission(open_.review.completion_submission_id)


class AcceptReport(_ReportDecision):
    """Saves what the customer will read (ADR 0015). The workflow finishes the work order
    afterwards, from the outbox event, and only then the customer sees it."""

    required_permission: ClassVar[Permission] = Permission.REPORT_REVIEW
    _outcome = DecisionOutcome.APPROVED
    _operation = Operation.ACCEPT_REPORT
    _action = "report.accepted"
    _has_customer_report = True

    def _apply(
        self, uow: UnitOfWork, actor: ActorContext, open_: OpenReview, comment: str | None
    ) -> DecisionResult:
        submission = self._submission(uow, open_)
        if (
            open_.review.status is ApprovalStatus.PENDING
            and submission.content.outcome is not CompletionOutcome.FIXED
        ):
            raise ReportNotFixedError()
        recorded = self._decide(uow, open_, comment, (Condition.OUTCOME_FIXED,))
        choices = open_.decision.customer_report or ReportChoices()
        report_id = save_completion_report(
            uow, open_.complaint, submission, review_id=open_.review.id, choices=choices
        )
        return self._record(
            uow,
            actor,
            open_,
            open_.complaint,
            recorded,
            event_type="ReportAccepted",
            payload={"submission_id": str(submission.id)},
            changes={
                "work_order_id": submission.work_order_id,
                "submission": submission.id,
                "completion_report": report_id,
                # Which files a customer may open since then, and which lines were chosen.
                "customer_report": choices.facts(),
            },
        )


class RequestReportChanges(_ReportDecision):
    """The same technician goes on. The admin's comment is the question to them."""

    required_permission: ClassVar[Permission] = Permission.REPORT_REVIEW
    _outcome = DecisionOutcome.CHANGES_REQUESTED
    _operation = Operation.REQUEST_REPORT_CHANGES
    _action = "report.changes_requested"
    _comment_required = True

    def _apply(
        self, uow: UnitOfWork, actor: ActorContext, open_: OpenReview, comment: str | None
    ) -> DecisionResult:
        submission = self._submission(uow, open_)
        recorded = self._decide(uow, open_, comment)
        work_order = uow.work.get(submission.work_order_id, lock=True)
        assignment = uow.work.open_assignment(work_order.id)
        if assignment is None:
            raise RuntimeError("a report under review always has its technician")
        move_work_order(
            uow,
            work_order,
            WorkOrderStatus.IN_PROGRESS,
            operation=self._operation,
            party=Party.ADMIN,
        )
        # The comment is for the technician. Customers read the history, so it is not there.
        moved = move_complaint(
            uow,
            open_.complaint,
            ComplaintStatus.IN_PROGRESS,
            operation=self._operation,
            party=Party.ADMIN,
        )
        question = ask(
            uow,
            NewInformationRequest(
                complaint_id=moved.id,
                work_order_id=work_order.id,
                kind=InformationRequestKind.REPORT_CORRECTION,
                source=InformationRequestSource.REPORT_REVIEW_CHANGES_REQUESTED,
                addressee_user_id=assignment.technician_user_id,
                addressee_role=Role.TECHNICIAN,
                prompt=comment or "",
                fields=CORRECTION_FIELDS,
                approval_request_id=open_.review.id,
            ),
        )
        return self._record(
            uow,
            actor,
            open_,
            moved,
            recorded,
            event_type="InformationRequested",
            payload={"information_request_id": str(question.id), "kind": question.kind},
            changes={"work_order_id": work_order.id, "submission": submission.id},
        )
