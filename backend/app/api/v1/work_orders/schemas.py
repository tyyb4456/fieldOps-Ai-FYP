from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.api.v1.complaints.schemas import ComplaintInfo
from app.api.v1.files.schemas import EvidenceIds
from app.api.v1.information_requests.schemas import InformationRequestDetails
from app.api.v1.setup.schemas import WorkHours
from app.api.v1.work_orders.investigation import InvestigationOut, investigation_out
from app.application.reviews.decisions import MAX_COMMENT
from app.application.work_orders.ports import (
    AssignmentRecord,
    SubmissionRecord,
    WorkOrderRecord,
    WorkUpdateRecord,
)
from app.application.work_orders.read import AssignedJob, WorkOrderDetails
from app.application.work_orders.schedule import MySchedule
from app.application.work_orders.skills import RequiredSkills
from app.application.work_orders.technician import CompletionResult
from app.domain.assets.enums import SkillRequirement
from app.domain.technicians.eligibility import JobSkill
from app.domain.work_orders.completion import MAX_ENTRIES, MAX_ENTRY, MAX_TEXT
from app.domain.work_orders.enums import (
    AssignmentStatus,
    CompletionOutcome,
    ValidationResult,
    WorkOrderStatus,
    WorkUpdateType,
)
from app.domain.work_orders.rules import (
    CLOSED_WORK,
    MAX_DESCRIPTION,
    MAX_DIGITS,
    MAX_UNIT,
    WorkOrderAction,
)


class AssignedFilter(StrEnum):
    ACTIVE = "active"
    FINISHED = "finished"


STATUSES = {
    AssignedFilter.ACTIVE: frozenset(WorkOrderStatus) - CLOSED_WORK,
    AssignedFilter.FINISHED: CLOSED_WORK,
}


class WorkOrderSummary(BaseModel):
    work_order_id: UUID
    display_reference: str
    status: WorkOrderStatus
    version: int = Field(description="Send this back as `expected_version`.")
    instructions: str | None
    scheduled_start: datetime | None
    scheduled_end: datetime | None
    started_at: datetime | None
    completed_at: datetime | None
    created_at: datetime

    @classmethod
    def of(cls, work_order: WorkOrderRecord) -> Self:
        return cls(**_summary(work_order))


def _summary(work_order: WorkOrderRecord) -> dict[str, object]:
    return {
        "work_order_id": work_order.id,
        "display_reference": work_order.reference,
        "status": work_order.status,
        "version": work_order.version,
        "instructions": work_order.instructions,
        "scheduled_start": work_order.scheduled_start,
        "scheduled_end": work_order.scheduled_end,
        "started_at": work_order.started_at,
        "completed_at": work_order.completed_at,
        "created_at": work_order.created_at,
    }


class AssignedWorkOrder(WorkOrderSummary):
    complaint: ComplaintInfo
    allowed_actions: list[WorkOrderAction] = Field(
        description="What this person can do now. The app offers nothing else."
    )

    @classmethod
    def of_job(cls, job: AssignedJob) -> Self:
        return cls(
            **_summary(job.work_order),
            complaint=ComplaintInfo.of_view(job.complaint),
            allowed_actions=list(job.allowed_actions),
        )


class TimeOffPeriod(BaseModel):
    starts_at: datetime
    ends_at: datetime


class MyScheduleOut(BaseModel):
    time_zone: str = Field(description="The technician's own clock. The work hours are on it.")
    work_hours: list[WorkHours]
    time_off: list[TimeOffPeriod] = Field(description="What has not ended yet, the next first.")
    at_work_now: bool = Field(description="Inside their work hours, and not on time off.")
    next_at_work: datetime | None = Field(description="Null: not within the next weeks.")
    open_jobs: int
    planned_jobs: list[WorkOrderSummary] = Field(
        description="Open jobs with a planned time, the next first."
    )

    @classmethod
    def of(cls, schedule: MySchedule) -> Self:
        return cls(
            time_zone=schedule.time_zone,
            work_hours=[
                WorkHours(weekday=shift.weekday, start_time=shift.start, end_time=shift.end)
                for shift in schedule.work_hours
            ],
            time_off=[
                TimeOffPeriod(starts_at=period.start, ends_at=period.end)
                for period in schedule.time_off
            ],
            at_work_now=schedule.at_work_now,
            next_at_work=schedule.next_at_work,
            open_jobs=schedule.open_jobs,
            planned_jobs=[WorkOrderSummary.of(job) for job in schedule.planned],
        )


class AssignedWorkOrderPage(BaseModel):
    items: list[AssignedWorkOrder]
    next_cursor: str | None


class RequiredSkillOut(BaseModel):
    skill_id: UUID
    code: str
    requirement: SkillRequirement

    @classmethod
    def of(cls, skill: JobSkill) -> Self:
        return cls(skill_id=skill.skill_id, code=skill.code, requirement=skill.requirement)


class AssignmentOut(BaseModel):
    assignment_id: UUID
    technician_id: UUID
    technician_name: str
    status: AssignmentStatus
    assigned_at: datetime | None
    started_at: datetime | None
    completed_at: datetime | None

    @classmethod
    def of(cls, assignment: AssignmentRecord) -> Self:
        return cls(
            assignment_id=assignment.id,
            technician_id=assignment.technician_id,
            technician_name=assignment.technician_name,
            status=assignment.status,
            assigned_at=assignment.assigned_at,
            started_at=assignment.started_at,
            completed_at=assignment.completed_at,
        )


class WorkUpdateOut(BaseModel):
    update_id: UUID
    observation_type: WorkUpdateType
    description: str
    value: Decimal | None = Field(description="Exactly as it was sent, as text.")
    unit: str | None
    observed_at: datetime | None
    author_name: str
    created_at: datetime

    @classmethod
    def of(cls, update: WorkUpdateRecord) -> Self:
        return cls(
            update_id=update.id,
            observation_type=update.update_type,
            description=update.description,
            value=update.value,
            unit=update.unit,
            observed_at=update.observed_at,
            author_name=update.author_name,
            created_at=update.created_at,
        )


class ReportOut(BaseModel):
    """One version of a technician's report."""

    submission_id: UUID
    version: int
    outcome: CompletionOutcome | None
    outcome_explanation: str | None
    work_performed: list[str]
    observations: list[str]
    parts_used: list[str]
    technician_notes: str | None
    validation_result: ValidationResult
    missing_fields: list[str]
    submitted_by: str
    submitted_at: datetime

    @classmethod
    def of(cls, submission: SubmissionRecord) -> Self:
        content = submission.content
        return cls(
            submission_id=submission.id,
            version=submission.version,
            outcome=content.outcome,
            outcome_explanation=content.outcome_explanation,
            work_performed=list(content.work_performed),
            observations=list(content.observations),
            parts_used=list(content.parts_used),
            technician_notes=content.technician_notes,
            validation_result=submission.validation_result,
            missing_fields=list(submission.missing_fields),
            submitted_by=submission.submitted_by,
            submitted_at=submission.created_at,
        )


class WorkOrderOut(WorkOrderSummary):
    complaint: ComplaintInfo
    allowed_actions: list[WorkOrderAction] = Field(
        description="What this person can do now. The app offers nothing else."
    )
    required_skills: list[RequiredSkillOut]
    assignment: AssignmentOut | None = Field(description="Who is responsible now.")
    assignment_history: list[AssignmentOut] = Field(description="For admins, oldest first.")
    updates: list[WorkUpdateOut]
    reports: list[ReportOut]
    information_requests: list[InformationRequestDetails] = Field(
        description="Open questions that the reader may see."
    )
    investigation: InvestigationOut | None = Field(
        description="Made before the assignment. Advice only."
    )

    @classmethod
    def of_details(cls, details: WorkOrderDetails) -> Self:
        return cls(
            **_summary(details.work_order),
            complaint=ComplaintInfo.of_view(details.complaint),
            allowed_actions=list(details.allowed_actions),
            required_skills=[RequiredSkillOut.of(skill) for skill in details.required_skills],
            assignment=None if details.assignment is None else AssignmentOut.of(details.assignment),
            assignment_history=[AssignmentOut.of(row) for row in details.history],
            updates=[WorkUpdateOut.of(update) for update in details.updates],
            reports=[ReportOut.of(report) for report in details.reports],
            information_requests=[
                InformationRequestDetails.of(request) for request in details.open_requests
            ],
            investigation=investigation_out(details.investigation),
        )


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


ExpectedVersion = Annotated[int, Field(ge=1, description="The work order's `version`.")]


class StartBody(_Body):
    expected_version: ExpectedVersion


class ReleaseBody(_Body):
    reason: Annotated[str, Field(min_length=1, max_length=MAX_COMMENT)] = Field(
        description="Saved in the audit log. Customers and technicians do not see it."
    )
    expected_version: ExpectedVersion


class ObservationBody(_Body):
    observation_type: WorkUpdateType
    description: Annotated[str, Field(min_length=1, max_length=MAX_DESCRIPTION)]
    value: Annotated[Decimal, Field(allow_inf_nan=False, max_digits=MAX_DIGITS)] | None = Field(
        default=None, description="Only for a measurement. It is kept exactly as sent."
    )
    unit: Annotated[str, Field(max_length=MAX_UNIT)] | None = None
    observed_at: datetime | None = None


ReportEntries = Annotated[
    list[Annotated[str, Field(max_length=MAX_ENTRY)]], Field(max_length=MAX_ENTRIES)
]


class CompletionBody(_Body):
    """May be incomplete the first time: the technician is then asked for the rest."""

    work_performed: ReportEntries = Field(default_factory=list)
    observations: ReportEntries = Field(default_factory=list)
    parts_used: ReportEntries = Field(default_factory=list)
    outcome: CompletionOutcome | None = None
    outcome_explanation: Annotated[str, Field(max_length=MAX_TEXT)] | None = Field(
        default=None, description="Required for `not_fixed`."
    )
    technician_notes: Annotated[str, Field(max_length=MAX_TEXT)] | None = None
    evidence_ids: EvidenceIds
    expected_version: ExpectedVersion


class CompletionOut(BaseModel):
    work_order_id: UUID
    submission_id: UUID
    submission_version: int
    validation_result: ValidationResult
    missing_fields: list[str]
    status: WorkOrderStatus

    @classmethod
    def of(cls, result: CompletionResult) -> Self:
        return cls(
            work_order_id=result.work_order_id,
            submission_id=result.submission_id,
            submission_version=result.submission_version,
            validation_result=result.validation_result,
            missing_fields=list(result.missing_fields),
            status=result.status,
        )


class RequiredSkillBody(_Body):
    skill_id: UUID
    requirement: SkillRequirement


class RequiredSkillsBody(_Body):
    skills: list[RequiredSkillBody] = Field(max_length=50)
    expected_version: ExpectedVersion


class RequiredSkillsOut(BaseModel):
    work_order_id: UUID
    version: int = Field(description="The work order's `version`.")
    skills: list[RequiredSkillOut]

    @classmethod
    def of(cls, required: RequiredSkills) -> Self:
        return cls(
            work_order_id=required.work_order_id,
            version=required.version,
            skills=[RequiredSkillOut.of(skill) for skill in required.skills],
        )
