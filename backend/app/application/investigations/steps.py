"""The steps of the investigation and the recommendation (Doc 06 §5.1, §5.3; ADR 0011).

Only the workflow calls them, with its fence. Each saves once for its key, and none changes the
status of the complaint or of the work order: the assignment review does that.
"""

from collections import Counter
from datetime import UTC, datetime
from typing import ClassVar
from uuid import UUID

from app.application.assignments.eligibility import find_eligible_technicians, job_requirements
from app.application.context import ActorContext
from app.application.investigations.investigator import InvestigationContext
from app.application.investigations.ports import InvestigationRecord
from app.application.permissions import Permission
from app.application.ports import UnitOfWork, UnitOfWorkFactory
from app.application.work_orders.ports import WorkOrderRecord
from app.application.work_orders.workflow import WorkflowStep
from app.application.workflow_runs.ports import Fence
from app.common.exceptions import ComplaintStateError, WorkOrderStateError
from app.domain.assets.enums import SkillRequirement
from app.domain.complaints.enums import ComplaintStatus
from app.domain.information_requests.enums import InformationRequestKind
from app.domain.technicians.eligibility import Assessment
from app.domain.technicians.ranking import RANKING_VERSION, rank_technicians
from app.domain.workflows.investigation import InvestigationOutcome


class ReadInvestigationContext:
    """What the investigator may know, and the report that exists already."""

    required_permission: ClassVar[Permission] = Permission.LIFECYCLE_ADVANCE

    def __init__(self, open_unit_of_work: UnitOfWorkFactory) -> None:
        self._open_unit_of_work = open_unit_of_work

    def execute(
        self, actor: ActorContext, work_order_id: UUID
    ) -> tuple[InvestigationContext, InvestigationRecord | None]:
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            work_order = uow.work.get(work_order_id)
            view = uow.lifecycle.view(work_order.complaint_id)
            complaint = view.complaint
            skills = uow.work.required_skills(work_order_id)
            context = InvestigationContext(
                organization_id=actor.organization_id,
                complaint_id=complaint.id,
                work_order_id=work_order_id,
                complaint_reference=complaint.reference,
                description=complaint.description,
                asset=view.asset,
                required_skills=tuple(
                    s.code for s in skills if s.requirement is SkillRequirement.REQUIRED
                ),
                preferred_skills=tuple(
                    s.code for s in skills if s.requirement is SkillRequirement.PREFERRED
                ),
                customer_answers=len(
                    uow.information_requests.answered(
                        complaint.id, InformationRequestKind.COMPLAINT_CLARIFICATION
                    )
                ),
                is_reopen=complaint.reopen_count > 0,
                earlier_visits=len(uow.work.completed_for(complaint.id)),
            )
            return context, uow.artifacts.investigation_for(work_order_id)


def _open_work_order(uow: UnitOfWork, complaint_id: UUID, work_order_id: UUID) -> WorkOrderRecord:
    """The complaint is locked and still being investigated, and this is its open work order.
    Otherwise the records have moved on, for example by a cancellation."""
    complaint = uow.lifecycle.get(complaint_id, lock=True)
    if complaint.status is not ComplaintStatus.INVESTIGATION_IN_PROGRESS:
        raise ComplaintStateError(details={"current_status": complaint.status})
    work_order = uow.work.open_for(complaint_id)
    if work_order is None or work_order.id != work_order_id:
        raise WorkOrderStateError(details={"work_order_id": str(work_order_id)})
    return work_order


class RecordInvestigation(WorkflowStep):
    """Saves the report, whatever its status. The investigator has checked the citations."""

    required_permission: ClassVar[Permission] = Permission.LIFECYCLE_ADVANCE
    _operation = "investigation.record"

    def execute(
        self,
        actor: ActorContext,
        work_order_id: UUID,
        outcome: InvestigationOutcome,
        *,
        run_id: UUID | None,
        idempotency_key: str,
        fence: Fence | None = None,
    ) -> UUID:
        """The ID of the report."""
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            done = self._begin(uow, idempotency_key, work_order_id=work_order_id)
            if done is not None:
                return done
            complaint_id = uow.work.get(work_order_id).complaint_id
            _open_work_order(uow, complaint_id, work_order_id)
            self._fenced(uow, fence)
            report = uow.artifacts.add_investigation(
                {
                    "complaint_id": complaint_id,
                    "work_order_id": work_order_id,
                    "workflow_run_id": run_id,
                    "outcome": outcome,
                }
            )
            # Counts and the status only: the findings can quote the customer.
            uow.audit.record(
                action="investigation.recorded",
                resource_type="work_order",
                resource_id=work_order_id,
                changes={
                    "complaint_id": complaint_id,
                    "investigation_report_id": report.id,
                    "status": outcome.status,
                    "reason": outcome.reason,
                    "searches": outcome.usage.searches,
                    "model_calls": outcome.usage.model_calls,
                },
            )
            return self._complete(uow, idempotency_key, report.id)


def _snapshot(assessment: Assessment) -> dict[str, object]:
    start = assessment.next_available_start
    return {
        "matched_skills": {s.code: s.proficiency.value for s in assessment.matched_skills},
        "preferred_skills": {s.code: s.proficiency.value for s in assessment.preferred_skills},
        "open_jobs": assessment.open_jobs,
        "max_active_jobs": assessment.max_active_jobs,
        "next_available_start": None if start is None else start.isoformat(),
    }


class RecommendTechnicians(WorkflowStep):
    """Ranks who may do the job now. It saves a recommendation also when nobody may, with the
    reasons, and it never assigns anybody (ADR 0011 decision 10)."""

    required_permission: ClassVar[Permission] = Permission.LIFECYCLE_ADVANCE
    _operation = "recommendation.record"

    def execute(
        self,
        actor: ActorContext,
        work_order_id: UUID,
        *,
        investigation_report_id: UUID | None,
        idempotency_key: str,
        fence: Fence | None = None,
    ) -> UUID:
        """The ID of the recommendation."""
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            done = self._begin(uow, idempotency_key, work_order_id=work_order_id)
            if done is not None:
                return done
            complaint_id = uow.work.get(work_order_id).complaint_id
            work_order = _open_work_order(uow, complaint_id, work_order_id)
            self._fenced(uow, fence)
            now = datetime.now(UTC)
            complaint = uow.lifecycle.get(complaint_id)
            result = find_eligible_technicians(
                uow, job_requirements(uow, complaint, work_order), now=now
            )
            by_id = {assessment.technician_id: assessment for assessment in result.eligible}
            ranked = rank_technicians(result.eligible, now=now)
            failing = Counter(
                reason.value for assessment in result.not_eligible for reason in assessment.reasons
            )
            feedback = [
                comment
                for comment in uow.reviews.assignment_rejections(work_order_id)
                if comment is not None
            ]
            recommendation = uow.artifacts.add_recommendation(
                {
                    "complaint_id": complaint_id,
                    "work_order_id": work_order_id,
                    "investigation_report_id": investigation_report_id,
                    "ranking_version": RANKING_VERSION,
                    "candidates": [
                        {
                            "technician_id": str(person.technician_id),
                            "rank": person.rank,
                            "reasons": [
                                {"code": reason.code.value, "count": reason.count}
                                for reason in person.reasons
                            ],
                            "snapshot": _snapshot(by_id[person.technician_id]),
                        }
                        for person in ranked
                    ],
                    "ineligible_counts": {} if ranked else dict(sorted(failing.items())),
                    "warnings": [warning.value for warning in result.warnings],
                    "feedback": feedback,
                }
            )
            uow.audit.record(
                action="recommendation.recorded",
                resource_type="work_order",
                resource_id=work_order_id,
                changes={
                    "complaint_id": complaint_id,
                    "recommendation_id": recommendation.id,
                    "candidates": len(ranked),
                    "ranking_version": RANKING_VERSION,
                },
            )
            return self._complete(uow, idempotency_key, recommendation.id)
