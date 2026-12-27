from collections.abc import Sequence
from datetime import date, datetime
from enum import StrEnum
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.api.v1.complaints.schemas import ComplaintInfo
from app.api.v1.files.schemas import FileOut
from app.api.v1.work_orders.investigation import InvestigationOut, investigation_out
from app.api.v1.work_orders.schemas import ReportOut, WorkUpdateOut
from app.application.reviews.decisions import MAX_COMMENT, DecisionResult
from app.application.reviews.ports import PendingReview
from app.application.reviews.read import ReviewDetails
from app.domain.approvals.attempts import REJECTION_CAP
from app.domain.approvals.enums import ApprovalStatus, ApprovalType, DecisionOutcome, ReviewKind
from app.domain.complaints.enums import ComplaintStatus, Priority, Severity
from app.domain.evidence.rules import FILES_PER_COMPLAINT
from app.domain.technicians.eligibility import (
    Assessment,
    EligibilityResult,
    HeldSkill,
    Ineligibility,
    RequirementWarning,
    TechnicianWarning,
)
from app.domain.technicians.enums import Proficiency
from app.domain.technicians.ranking import RankedTechnician, RankReasonCode
from app.domain.work_orders.completion import MAX_ENTRIES
from app.domain.work_orders.customer_report import ReportChoices


class ReviewTypeFilter(StrEnum):
    COMPLAINT = "complaint"
    ASSIGNMENT = "assignment"
    REPORT = "report"
    CANCELLATION_REQUEST = "cancellation_request"


APPROVAL_TYPES = {
    ReviewTypeFilter.COMPLAINT: ApprovalType.COMPLAINT_REVIEW,
    ReviewTypeFilter.ASSIGNMENT: ApprovalType.ASSIGNMENT_REVIEW,
    ReviewTypeFilter.REPORT: ApprovalType.REPORT_REVIEW,
    ReviewTypeFilter.CANCELLATION_REQUEST: ApprovalType.CANCELLATION_REQUEST,
}


class Decision(StrEnum):
    APPROVE = "approve"
    REJECT = "reject"
    REQUEST_CHANGES = "request_changes"


DECISIONS = {
    DecisionOutcome.APPROVED: Decision.APPROVE,
    DecisionOutcome.REJECTED: Decision.REJECT,
    DecisionOutcome.CHANGES_REQUESTED: Decision.REQUEST_CHANGES,
}


class PendingReviewItem(BaseModel):
    review_id: UUID
    type: ApprovalType
    kind: ReviewKind | None
    version: int
    requested_at: datetime
    reason: str | None
    complaint_id: UUID
    complaint_reference: str
    complaint_status: ComplaintStatus
    severity: Severity | None
    priority: Priority
    description: str
    account_name: str

    @classmethod
    def of(cls, pending: PendingReview) -> Self:
        return cls(
            review_id=pending.review.id,
            type=pending.review.approval_type,
            kind=pending.review.kind,
            version=pending.review.version,
            requested_at=pending.review.created_at,
            reason=pending.review.reason,
            complaint_id=pending.review.complaint_id,
            complaint_reference=pending.complaint_reference,
            complaint_status=pending.complaint_status,
            severity=pending.severity,
            priority=pending.priority,
            description=pending.description,
            account_name=pending.account_name,
        )


class PendingReviewPage(BaseModel):
    items: list[PendingReviewItem]
    next_cursor: str | None


class DecisionDetails(BaseModel):
    decision_id: UUID
    decision: Decision
    comment: str | None
    decided_by: str
    recorded_at: datetime


class CustomerAnswer(BaseModel):
    question: str
    answers: dict[str, object]
    answered_by: str
    answered_at: datetime


class HeldSkillOut(BaseModel):
    code: str
    proficiency: Proficiency
    valid_until: date | None


class RankReasonOut(BaseModel):
    code: RankReasonCode
    count: int | None = Field(description="How many, for the codes that count something.")


class TechnicianAssessment(BaseModel):
    technician_id: UUID
    name: str
    rank: int | None = Field(
        description="1 is the best fit. Null for a technician who is not eligible."
    )
    rank_reasons: list[RankReasonOut] = Field(description="The facts that the rank comes from.")
    reasons: list[Ineligibility] = Field(description="Empty for an eligible technician.")
    missing_skills: list[str]
    expired_skills: list[str]
    matched_skills: list[HeldSkillOut]
    preferred_skills: list[HeldSkillOut]
    region_matches: bool | None = Field(description="Null when the job has no region.")
    open_jobs: int
    max_active_jobs: int | None
    next_available_start: datetime | None
    warnings: list[TechnicianWarning]

    @classmethod
    def of(cls, assessment: Assessment, ranked: RankedTechnician | None = None) -> Self:
        return cls(
            technician_id=assessment.technician_id,
            name=assessment.name,
            rank=None if ranked is None else ranked.rank,
            rank_reasons=[]
            if ranked is None
            else [RankReasonOut(code=r.code, count=r.count) for r in ranked.reasons],
            reasons=list(assessment.reasons),
            missing_skills=list(assessment.missing_skills),
            expired_skills=list(assessment.expired_skills),
            matched_skills=_held(assessment.matched_skills),
            preferred_skills=_held(assessment.preferred_skills),
            region_matches=assessment.region_matches,
            open_jobs=assessment.open_jobs,
            max_active_jobs=assessment.max_active_jobs,
            next_available_start=assessment.next_available_start,
            warnings=list(assessment.warnings),
        )


def _held(skills: Sequence[HeldSkill]) -> list[HeldSkillOut]:
    return [
        HeldSkillOut(code=s.code, proficiency=s.proficiency, valid_until=s.valid_until)
        for s in skills
    ]


class AssignmentCandidates(BaseModel):
    """Calculated for this request. The decision checks again."""

    eligible: list[TechnicianAssessment] = Field(description="Best fit first.")
    not_eligible: list[TechnicianAssessment]
    warnings: list[RequirementWarning]


class AttemptOut(BaseModel):
    number: int = Field(description="Which try since the work order was created or released.")
    of: int = Field(description="Rejections allowed before the admin must choose by hand.")


class EarlierWorkOut(BaseModel):
    work_order_id: UUID
    display_reference: str
    technician_name: str | None
    completed_at: datetime | None
    report: ReportOut | None


class ReviewDetailsOut(BaseModel):
    review_id: UUID
    type: ApprovalType
    kind: ReviewKind | None
    version: int = Field(description="Send this back as `expected_version` with the decision.")
    status: ApprovalStatus
    requested_at: datetime
    reason: str | None
    closed_reason: str | None
    decision: DecisionDetails | None
    allowed_actions: list[Decision] = Field(
        description="The decisions that are possible now. The app offers nothing else."
    )
    complaint: ComplaintInfo
    customer_answers: list[CustomerAnswer]
    work_order_id: UUID | None
    technicians: AssignmentCandidates | None = Field(
        description="Only while an assignment review is pending."
    )
    investigation: InvestigationOut | None = Field(description="Only for an assignment review.")
    attempt: AttemptOut | None = Field(description="Only for an assignment review.")
    manual_selection: bool = Field(
        description="After 3 rejections: the admin must choose a technician; no rejection."
    )
    report: ReportOut | None = Field(
        description="The report under review. For a reopen review, the last one before it."
    )
    work_updates: list[WorkUpdateOut]
    shareable_files: list[FileOut] = Field(
        description="Only while a report can be accepted: the technician's files that can go into"
        " `customer_report.file_ids`."
    )
    earlier_work: list[EarlierWorkOut] = Field(description="Only for a reopen review.")

    @classmethod
    def of(cls, details: ReviewDetails) -> Self:
        review, decision = details.review, details.decision
        return cls(
            review_id=review.id,
            type=review.approval_type,
            kind=review.kind,
            version=review.version,
            status=review.status,
            requested_at=review.created_at,
            reason=review.reason,
            closed_reason=review.closed_reason,
            decision=None
            if decision is None
            else DecisionDetails(
                decision_id=decision.id,
                decision=DECISIONS[decision.outcome],
                comment=decision.reason,
                decided_by=decision.decided_by,
                recorded_at=decision.decided_at,
            ),
            allowed_actions=[DECISIONS[outcome] for outcome in details.allowed_decisions],
            complaint=ComplaintInfo.of_view(details.complaint),
            customer_answers=[
                CustomerAnswer(
                    question=answer.prompt,
                    answers=dict(answer.answers),
                    answered_by=answer.answered_by,
                    answered_at=answer.answered_at,
                )
                for answer in details.answers
            ],
            work_order_id=review.work_order_id,
            technicians=None
            if details.technicians is None
            else AssignmentCandidates(
                eligible=_ranked(details),
                not_eligible=[TechnicianAssessment.of(a) for a in details.technicians.not_eligible],
                warnings=list(details.technicians.warnings),
            ),
            investigation=_investigation(details),
            attempt=None
            if review.attempt is None
            else AttemptOut(number=review.attempt, of=REJECTION_CAP),
            manual_selection=review.manual_selection,
            report=None if details.report is None else ReportOut.of(details.report),
            work_updates=[WorkUpdateOut.of(update) for update in details.work_updates],
            shareable_files=[FileOut.of(file) for file in details.shareable_files],
            earlier_work=[
                EarlierWorkOut(
                    work_order_id=earlier.work_order.id,
                    display_reference=earlier.work_order.reference,
                    technician_name=earlier.technician_name,
                    completed_at=earlier.work_order.completed_at,
                    report=None if earlier.report is None else ReportOut.of(earlier.report),
                )
                for earlier in details.earlier_work
            ],
        )


def _ranked(details: ReviewDetails) -> list[TechnicianAssessment]:
    if details.technicians is None:
        return []
    return ranked_out(details.technicians, details.ranking)


def ranked_out(
    technicians: EligibilityResult, ranking: Sequence[RankedTechnician]
) -> list[TechnicianAssessment]:
    """The eligible ones, best fit first."""
    ranks = {ranked.technician_id: ranked for ranked in ranking}
    out = [TechnicianAssessment.of(a, ranks.get(a.technician_id)) for a in technicians.eligible]
    return sorted(out, key=lambda t: (t.rank is None, t.rank or 0))


def _investigation(details: ReviewDetails) -> InvestigationOut | None:
    return investigation_out(details.investigation)


Lines = Annotated[
    list[Annotated[int, Field(ge=0, lt=MAX_ENTRIES)]],
    Field(
        default_factory=list,
        max_length=MAX_ENTRIES,
        description="Places in the list of the same name in `report`, from 0.",
    ),
]


class CustomerReportChoices(BaseModel):
    """What the customer reads of the technician's report. A line is shown as it is, or not."""

    model_config = ConfigDict(extra="forbid")

    hidden_work: Lines
    hidden_parts: Lines
    shown_observations: Lines
    file_ids: Annotated[
        list[UUID],
        Field(
            default_factory=list,
            max_length=FILES_PER_COMPLAINT,
            description="From `shareable_files` of the review.",
        ),
    ]

    def choices(self) -> ReportChoices:
        return ReportChoices(
            hidden_work=frozenset(self.hidden_work),
            hidden_parts=frozenset(self.hidden_parts),
            shown_observations=frozenset(self.shown_observations),
            file_ids=frozenset(self.file_ids),
        )


class DecisionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: Decision
    expected_version: int = Field(ge=1, description="The review's `version`.")
    comment: str | None = Field(
        default=None,
        max_length=MAX_COMMENT,
        description="Required for `reject` and `request_changes`. For a complaint, the customer"
        " can read it then. For a report, it is the question to the technician. For a request to"
        " cancel, the customer can always read it.",
    )
    customer_report: CustomerReportChoices | None = Field(
        default=None,
        description="Only to `approve` a report. Without it, the customer reads the work and the"
        " parts, and no observations or files.",
    )


class AssignmentChoice(StrEnum):
    APPROVE = "approve"
    REJECT = "reject"


class AssignmentDecisionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: AssignmentChoice
    technician_id: UUID | None = Field(
        default=None, description="Required for `approve`, and not allowed for `reject`."
    )
    expected_version: int = Field(ge=1, description="The review's `version`.")
    comment: str | None = Field(
        default=None, max_length=MAX_COMMENT, description="Required for `reject`."
    )

    @model_validator(mode="after")
    def _technician_fits(self) -> Self:
        if (self.decision is AssignmentChoice.APPROVE) != (self.technician_id is not None):
            raise ValueError("technician_id is required for approve, and only for approve")
        return self


class DecisionRecorded(BaseModel):
    """``scheduled`` means that an event was saved. The next step has not happened yet."""

    review_id: UUID
    decision_id: UUID
    decision: Decision
    status: Literal["recorded"] = "recorded"
    complaint_id: UUID
    complaint_status: ComplaintStatus
    workflow_resume: Literal["scheduled"] = "scheduled"
    recorded_at: datetime

    @classmethod
    def of(cls, result: DecisionResult) -> Self:
        return cls(
            review_id=result.review_id,
            decision_id=result.decision_id,
            decision=DECISIONS[result.outcome],
            complaint_id=result.complaint_id,
            complaint_status=result.complaint_status,
            recorded_at=result.recorded_at,
        )
