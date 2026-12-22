"""An admin's answer to an assignment review (Doc 02 §2.29, Doc 09 §13.2)."""

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import ClassVar
from uuid import UUID

from app.application.assignments.eligibility import find_eligible_technicians, job_requirements
from app.application.complaints.ports import ComplaintRecord
from app.application.context import ActorContext
from app.application.lifecycle import create_assignment, move_complaint, move_work_order
from app.application.permissions import Permission
from app.application.ports import UnitOfWork
from app.application.reviews.decisions import (
    DecisionInput,
    DecisionResult,
    OpenReview,
    OrdinaryDecision,
    ReviewDecision,
    clean_comment,
)
from app.application.work_orders.ports import WorkOrderRecord
from app.common.exceptions import (
    ManualSelectionRequiredError,
    NotFoundError,
    TechnicianNotEligibleError,
)
from app.domain.approvals.enums import ApprovalType, DecisionOutcome
from app.domain.complaints.enums import ComplaintStatus
from app.domain.lifecycle import Operation, Party
from app.domain.technicians.eligibility import Assessment, JobRequirements, RequirementWarning
from app.domain.work_orders.enums import WorkOrderStatus


class _AssignmentDecision(ReviewDecision):
    _approval_type = ApprovalType.ASSIGNMENT_REVIEW

    def _work_order(self, uow: UnitOfWork, open_: OpenReview) -> WorkOrderRecord:
        if open_.review.work_order_id is None:
            raise RuntimeError("an assignment review always has a work order")
        return uow.work.get(open_.review.work_order_id, lock=True)


@dataclass(frozen=True, slots=True, kw_only=True)
class SuitableTechnician:
    job: JobRequirements
    assessment: Assessment
    # About the job, not about the technician.
    warnings: tuple[RequirementWarning, ...]


def check_technician(
    uow: UnitOfWork,
    complaint: ComplaintRecord,
    work_order: WorkOrderRecord,
    technician_id: UUID,
    *,
    now: datetime,
) -> SuitableTechnician:
    """The rules, now. Raises ``TechnicianNotEligibleError`` with the reasons, and
    ``NotFoundError`` for a technician of another organization. It locks nothing."""
    job = job_requirements(uow, complaint, work_order)
    result = find_eligible_technicians(uow, job, now=now, technician_ids=[technician_id])
    assessment = next(iter((*result.eligible, *result.not_eligible)), None)
    if assessment is None:
        raise NotFoundError()
    if not assessment.is_eligible:
        raise TechnicianNotEligibleError(
            details={
                "reasons": list(assessment.reasons),
                "missing_skills": list(assessment.missing_skills),
                "expired_skills": list(assessment.expired_skills),
            }
        )
    return SuitableTechnician(job=job, assessment=assessment, warnings=result.warnings)


class ApproveAssignment(_AssignmentDecision):
    """The admin chooses the technician. The rules run again here, because the list that the
    admin saw may be old. The technician's row is locked, so one person cannot get two jobs
    at the same time and end up above their limit."""

    required_permission: ClassVar[Permission] = Permission.ASSIGNMENT_APPROVE
    _outcome = DecisionOutcome.APPROVED
    _operation = Operation.APPROVE_ASSIGNMENT
    _action = "assignment.approved"

    def execute(
        self,
        actor: ActorContext,
        decision: DecisionInput,
        *,
        technician_id: UUID,
        idempotency_key: str,
    ) -> DecisionResult:
        """From the review screen."""
        actor.require(self.required_permission)
        comment = clean_comment(decision.comment, required=self._comment_required)
        with self._open_unit_of_work(actor) as uow:
            stored = self._begin(
                uow, decision, comment, idempotency_key, {"technician_id": technician_id}
            )
            if stored is not None:
                return self._replay(decision, stored)
            result = self.decide_in(uow, actor, decision, technician_id=technician_id)
            self._complete(uow, idempotency_key, result)
            uow.commit()
            return result

    def decide_in(
        self,
        uow: UnitOfWork,
        actor: ActorContext,
        decision: DecisionInput,
        *,
        technician_id: UUID,
    ) -> DecisionResult:
        """In the caller's transaction, which commits. The click on a card calls this."""
        actor.require(self.required_permission)
        comment = clean_comment(decision.comment, required=self._comment_required)
        open_ = self._open(uow, decision)
        recorded = self._decide(uow, open_, comment)
        work_order = self._work_order(uow, open_)

        uow.technicians.lock_for_assignment(technician_id)
        now = datetime.now(UTC)
        found = check_technician(uow, open_.complaint, work_order, technician_id, now=now)

        assignment = create_assignment(
            uow,
            {
                "work_order_id": work_order.id,
                "technician_profile_id": technician_id,
                "assigned_at": now,
                "criteria_snapshot": _snapshot(found.job, found.assessment, found.warnings),
            },
            operation=self._operation,
            party=Party.ADMIN,
        )
        uow.reviews.link_assignment(open_.review.id, assignment.id)
        move_work_order(
            uow,
            work_order,
            WorkOrderStatus.ASSIGNED,
            operation=self._operation,
            party=Party.ADMIN,
        )
        moved = move_complaint(
            uow,
            open_.complaint,
            ComplaintStatus.ASSIGNED,
            operation=self._operation,
            party=Party.ADMIN,
        )
        return self._record(
            uow,
            actor,
            open_,
            moved,
            recorded,
            event_type="AssignmentConfirmed",
            payload={
                "assignment_id": str(assignment.id),
                "technician_id": str(technician_id),
            },
            changes={
                "work_order_id": work_order.id,
                "assignment_id": assignment.id,
                "technician_id": technician_id,
                "warnings": list(found.warnings),
            },
        )


def _snapshot(
    job: JobRequirements, assessment: Assessment, warnings: tuple[RequirementWarning, ...]
) -> dict[str, object]:
    """Why this person was allowed to do it, as it was at that moment."""
    return {
        "required_skills": {skill.code: skill.requirement for skill in job.skills},
        "region_id": None if job.region_id is None else str(job.region_id),
        "matched_skills": [skill.code for skill in assessment.matched_skills],
        "preferred_skills": [skill.code for skill in assessment.preferred_skills],
        "open_jobs": assessment.open_jobs,
        "max_active_jobs": assessment.max_active_jobs,
        "warnings": list(warnings),
    }


class RejectAssignment(_AssignmentDecision, OrdinaryDecision):
    """ "None of these." The event makes the workflow prepare a new review."""

    required_permission: ClassVar[Permission] = Permission.ASSIGNMENT_REJECT
    _outcome = DecisionOutcome.REJECTED
    _operation = Operation.REJECT_ASSIGNMENT
    _action = "assignment.rejected"
    _comment_required = True

    def _apply(
        self, uow: UnitOfWork, actor: ActorContext, open_: OpenReview, comment: str | None
    ) -> DecisionResult:
        if open_.review.manual_selection:
            # After the cap the admin chooses (ADR 0011 decision 12).
            raise ManualSelectionRequiredError()
        recorded = self._decide(uow, open_, comment)
        # The comment is about staff. It does not go into the history, which customers read.
        moved = move_complaint(
            uow,
            open_.complaint,
            ComplaintStatus.INVESTIGATION_IN_PROGRESS,
            operation=self._operation,
            party=Party.ADMIN,
        )
        return self._record(
            uow,
            actor,
            open_,
            moved,
            recorded,
            event_type="AssignmentRejected",
            changes={"work_order_id": open_.review.work_order_id},
        )
