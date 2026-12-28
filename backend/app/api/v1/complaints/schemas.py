from datetime import datetime
from enum import StrEnum
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictFloat,
    StrictInt,
    StrictStr,
    StringConstraints,
)

from app.api.v1.files.schemas import EvidenceIds, FileOut
from app.api.v1.information_requests.schemas import InformationRequestDetails
from app.application.complaints.cancel import CancelOutcome, CancelResult
from app.application.complaints.create import SimilarComplaint
from app.application.complaints.ports import (
    ComplaintRecord,
    ComplaintView,
    ListedComplaint,
    NoteRecord,
    TimelineEntry,
)
from app.application.complaints.read import ComplaintDetails
from app.application.complaints.resolution import ResolutionResult
from app.application.completion_reports.read import CompletionReportView
from app.application.reviews.decisions import MAX_COMMENT
from app.common.types import ActorType
from app.domain.approvals.enums import ApprovalStatus, ApprovalType
from app.domain.complaints.enums import (
    CancelReason,
    ClosedBy,
    ComplaintStatus,
    Priority,
    RelationKind,
    Severity,
)
from app.domain.complaints.rules import (
    MAX_DESCRIPTION,
    MAX_NOTE,
    MAX_SYMPTOMS,
    ComplaintAction,
    MatchReason,
)
from app.domain.work_orders.enums import CompletionOutcome, WorkOrderStatus

SymptomValue = StrictBool | StrictInt | StrictFloat | StrictStr
Comment = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_COMMENT)
]
ComplaintVersion = Annotated[int, Field(ge=1, description="The complaint's `version`.")]


class ComplaintState(StrEnum):
    OPEN = "open"
    FINISHED = "finished"


class ComplaintCreate(BaseModel):
    """Unknown fields are refused, so nobody can believe that a sent organization or priority
    had an effect."""

    model_config = ConfigDict(extra="forbid")

    description: Annotated[str, Field(min_length=1, max_length=MAX_DESCRIPTION)]
    asset_id: UUID | None = None
    customer_account_id: UUID | None = Field(
        default=None,
        description="Only without an asset, by a person who belongs to several accounts.",
    )
    symptoms: dict[str, SymptomValue] = Field(default_factory=dict, max_length=MAX_SYMPTOMS)
    severity: Severity | None = None
    confirm_not_duplicate: bool = False
    follow_up_of_complaint_id: UUID | None = None


class ComplaintCreated(BaseModel):
    complaint_id: UUID
    display_reference: str
    status: ComplaintStatus
    created_at: datetime


class ComplaintItem(BaseModel):
    complaint_id: UUID
    display_reference: str
    status: ComplaintStatus
    description: str
    content_deleted_at: datetime | None = Field(
        description="Since then its words and files are gone. Then `description` is empty."
    )
    severity: Severity | None
    priority: Priority | None = Field(description="Not shown to customers.")
    asset_id: UUID | None
    version: int
    created_at: datetime
    updated_at: datetime

    @classmethod
    def of(cls, complaint: ComplaintRecord) -> Self:
        return cls(**_item(complaint))


def _item(complaint: ComplaintRecord) -> dict[str, object]:
    return {
        "complaint_id": complaint.id,
        "display_reference": complaint.reference,
        "status": complaint.status,
        "description": complaint.description,
        "content_deleted_at": complaint.content_deleted_at,
        "severity": complaint.severity,
        "priority": complaint.priority,
        "asset_id": complaint.asset_id,
        "version": complaint.version,
        "created_at": complaint.created_at,
        "updated_at": complaint.updated_at,
    }


class ListedComplaintOut(ComplaintItem):
    account_name: str
    asset_type: str | None
    asset_reference: str | None

    @classmethod
    def of_listed(cls, complaint: ListedComplaint) -> Self:
        return cls(
            **_item(complaint),
            account_name=complaint.account_name,
            asset_type=complaint.asset_type,
            asset_reference=complaint.asset_reference,
        )


class ComplaintPage(BaseModel):
    items: list[ListedComplaintOut]
    next_cursor: str | None


class AssetDetails(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    reference: str | None
    type_name: str
    manufacturer: str | None
    model: str | None
    serial_number: str | None
    site_address: str | None
    location: str | None


class LinkedComplaint(BaseModel):
    complaint_id: UUID
    display_reference: str
    status: ComplaintStatus


class Related(BaseModel):
    """Only complaints that the reader may see."""

    follow_up_of: LinkedComplaint | None = None
    duplicate_of: LinkedComplaint | None = None
    follow_ups: list[LinkedComplaint] = Field(default_factory=list)


class LinkedWorkOrder(BaseModel):
    work_order_id: UUID
    display_reference: str
    status: WorkOrderStatus


class NoteOut(BaseModel):
    note_id: UUID
    body: str
    author_name: str
    created_at: datetime

    @classmethod
    def of(cls, note: NoteRecord) -> Self:
        return cls(
            note_id=note.id,
            body=note.body,
            author_name=note.author_name,
            created_at=note.created_at,
        )


class ComplaintInfo(ComplaintItem):
    """The complaint with the names a person needs."""

    summary: str | None
    symptoms: dict[str, object]
    account_name: str
    reported_by: str
    asset: AssetDetails | None
    completed_at: datetime | None
    closed_by: ClosedBy | None
    confirmation_due_at: datetime | None
    reopen_count: int
    cancelled_at: datetime | None
    cancel_reason_code: CancelReason | None
    cancel_reason_text: str | None
    related: Related
    work_orders: list[LinkedWorkOrder]
    notes: list[NoteOut] = Field(description="What the customer added later, oldest first.")

    @classmethod
    def of_view(cls, view: ComplaintView) -> Self:
        return cls(**_info(view))


def _info(view: ComplaintView) -> dict[str, object]:
    complaint = view.complaint
    link = (
        None
        if view.related_to is None
        else LinkedComplaint(
            complaint_id=view.related_to.id,
            display_reference=view.related_to.reference,
            status=view.related_to.status,
        )
    )
    return {
        **_item(complaint),
        "summary": complaint.summary,
        "symptoms": dict(complaint.symptoms or {}),
        "account_name": view.account_name,
        "reported_by": view.reported_by,
        "asset": None if view.asset is None else AssetDetails.model_validate(view.asset),
        "completed_at": complaint.completed_at,
        "closed_by": complaint.closed_by,
        "confirmation_due_at": view.confirmation_due_at,
        "reopen_count": complaint.reopen_count,
        "cancelled_at": complaint.cancelled_at,
        "cancel_reason_code": complaint.cancel_reason_code,
        "cancel_reason_text": complaint.cancel_reason_text,
        "related": Related(
            follow_up_of=link if complaint.relation_kind is RelationKind.FOLLOW_UP else None,
            duplicate_of=link if complaint.relation_kind is RelationKind.DUPLICATE_OF else None,
            follow_ups=[
                LinkedComplaint(
                    complaint_id=row.id, display_reference=row.reference, status=row.status
                )
                for row in view.follow_ups
            ],
        ),
        "work_orders": [
            LinkedWorkOrder(
                work_order_id=row.id, display_reference=row.reference, status=row.status
            )
            for row in view.work_orders
        ],
        "notes": [NoteOut.of(note) for note in view.notes],
    }


class CancellationRequestOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    requested_at: datetime
    reason: str | None
    status: ApprovalStatus
    answer: str | None = Field(
        description="The admin's comment, or why nobody had to decide any more."
    )


class PendingReviewLink(BaseModel):
    review_id: UUID
    type: ApprovalType


class ComplaintDetailsOut(ComplaintInfo):
    allowed_actions: list[ComplaintAction] = Field(
        description="What this person can do now. The app offers nothing else."
    )
    reopen_deadline: datetime | None
    information_requests: list[InformationRequestDetails] = Field(
        description="Open questions that the reader may see."
    )
    cancellation_request: CancellationRequestOut | None = Field(
        description="The customer's last request to cancel. Not shown to technicians."
    )
    pending_reviews: list[PendingReviewLink] = Field(
        description="What an admin must decide about it. Empty for others."
    )

    @classmethod
    def of_details(cls, details: ComplaintDetails) -> Self:
        return cls(
            **_info(details.view),
            allowed_actions=list(details.allowed_actions),
            reopen_deadline=details.reopen_deadline,
            information_requests=[
                InformationRequestDetails.of(request) for request in details.open_requests
            ],
            cancellation_request=None
            if details.cancellation_request is None
            else CancellationRequestOut.model_validate(details.cancellation_request),
            pending_reviews=[
                PendingReviewLink(review_id=review.id, type=review.approval_type)
                for review in details.pending_reviews
            ],
        )


class SimilarComplaintOut(BaseModel):
    complaint_id: UUID
    display_reference: str
    status: ComplaintStatus
    created_at: datetime
    description: str = Field(description="The first part of it.")
    match_reason: MatchReason
    allowed_actions: list[ComplaintAction] = Field(
        description="`add_note`, `reopen`, or `report_again`: instead of a new complaint."
    )

    @classmethod
    def of(cls, similar: SimilarComplaint) -> Self:
        return cls(
            complaint_id=similar.complaint_id,
            display_reference=similar.reference,
            status=similar.status,
            created_at=similar.created_at,
            description=similar.description,
            match_reason=similar.match_reason,
            allowed_actions=list(similar.allowed_actions),
        )


class SimilarComplaints(BaseModel):
    items: list[SimilarComplaintOut]


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class NoteCreate(_Body):
    body: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_NOTE)
    ]
    evidence_ids: EvidenceIds


class CancelBody(_Body):
    reason_text: Comment
    expected_version: ComplaintVersion


class CancelOut(BaseModel):
    result: CancelOutcome = Field(
        description="`cancellation_requested`: work has started, so an admin decides."
    )
    status: ComplaintStatus
    review_id: UUID | None = Field(description="The request that an admin decides.")

    @classmethod
    def of(cls, result: CancelResult) -> Self:
        return cls(result=result.result, status=result.status, review_id=result.review_id)


class ResolutionBody(_Body):
    outcome: CompletionOutcome
    comment: Annotated[str, Field(max_length=MAX_COMMENT)] | None = Field(
        default=None, description="Required for `not_fixed`."
    )
    evidence_ids: EvidenceIds
    expected_version: ComplaintVersion


class ReopenBody(_Body):
    reason: Comment
    evidence_ids: EvidenceIds
    expected_version: ComplaintVersion


class ResolutionOut(BaseModel):
    status: ComplaintStatus
    review_id: UUID | None = Field(description="The new review, when the problem is not fixed.")

    @classmethod
    def of(cls, result: ResolutionResult) -> Self:
        return cls(status=result.status, review_id=result.review_id)


class CompletionReportOut(BaseModel):
    """What was done, in the words of the technician and as an admin approved it. It never
    says who the technician was."""

    report_id: UUID
    complaint_reference: str
    equipment: AssetDetails | None = Field(description="As it was called when the job ended.")
    finished_at: datetime | None = Field(
        description="Null: the job is not finished, and only admins see the report."
    )
    outcome: Literal[CompletionOutcome.FIXED] = CompletionOutcome.FIXED
    work_performed: list[str]
    parts_used: list[str]
    observations: list[str]
    files: list[FileOut]

    @classmethod
    def of(cls, view: CompletionReportView) -> Self:
        report = view.report
        return cls(
            report_id=report.id,
            complaint_reference=report.reference,
            equipment=None
            if report.equipment is None
            else AssetDetails.model_validate(report.equipment),
            finished_at=report.finished_at,
            work_performed=list(report.lines.work_performed),
            parts_used=list(report.lines.parts_used),
            observations=list(report.lines.observations),
            files=[FileOut.of(file) for file in view.files],
        )


class CompletionReportList(BaseModel):
    items: list[CompletionReportOut]


class TimelineItem(BaseModel):
    id: UUID
    at: datetime
    previous_status: ComplaintStatus | None
    status: ComplaintStatus
    reason: str | None
    by: Literal["customer", "staff", "system"]
    actor_name: str | None = Field(description="Names of staff are shown to admins only.")

    @classmethod
    def of(cls, entry: TimelineEntry) -> Self:
        by: Literal["customer", "staff", "system"] = "system"
        if entry.actor_type is ActorType.USER:
            by = "customer" if entry.by_customer else "staff"
        return cls(
            id=entry.id,
            at=entry.at,
            previous_status=entry.previous_status,
            status=entry.status,
            reason=entry.reason,
            by=by,
            actor_name=entry.actor_name,
        )


class TimelinePage(BaseModel):
    items: list[TimelineItem]
    next_cursor: str | None
