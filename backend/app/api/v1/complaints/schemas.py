from datetime import datetime
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictFloat, StrictInt, StrictStr

from app.api.v1.information_requests.schemas import InformationRequestDetails
from app.application.complaints.ports import ComplaintRecord, ComplaintView, TimelineEntry
from app.application.complaints.read import ComplaintDetails
from app.common.types import ActorType
from app.domain.approvals.enums import ApprovalStatus
from app.domain.complaints.enums import (
    CancelReason,
    ClosedBy,
    ComplaintStatus,
    Priority,
    RelationKind,
    Severity,
)
from app.domain.complaints.rules import MAX_DESCRIPTION, MAX_SYMPTOMS, ComplaintAction
from app.domain.work_orders.enums import WorkOrderStatus

SymptomValue = StrictBool | StrictInt | StrictFloat | StrictStr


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
        "severity": complaint.severity,
        "priority": complaint.priority,
        "asset_id": complaint.asset_id,
        "version": complaint.version,
        "created_at": complaint.created_at,
        "updated_at": complaint.updated_at,
    }


class ComplaintPage(BaseModel):
    items: list[ComplaintItem]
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
        "notes": [
            NoteOut(
                note_id=note.id,
                body=note.body,
                author_name=note.author_name,
                created_at=note.created_at,
            )
            for note in view.notes
        ],
    }


class CancellationRequestOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    requested_at: datetime
    reason: str | None
    status: ApprovalStatus
    answer: str | None = Field(
        description="The admin's comment, or why nobody had to decide any more."
    )


class ComplaintDetailsOut(ComplaintInfo):
    allowed_actions: list[ComplaintAction]
    reopen_deadline: datetime | None
    information_requests: list[InformationRequestDetails] = Field(
        description="Open questions that the reader may see."
    )
    cancellation_request: CancellationRequestOut | None = Field(
        description="The customer's last request to cancel. Not shown to technicians."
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
        )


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
