"""What an admin corrects or ends on a complaint (Doc 09 §10.6, §27.7)."""

from typing import Literal, Self
from uuid import UUID

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.api.dependencies.context import CurrentActor, IdempotencyKey, UnitOfWorkFactoryDep
from app.api.pagination import decode_cursor, encode_cursor
from app.api.v1.complaints.routes import Limit, SearchText
from app.api.v1.complaints.schemas import (
    CancelOut,
    Comment,
    ComplaintItem,
    ComplaintPage,
    ComplaintVersion,
    ListedComplaintOut,
)
from app.application.complaints.cancel import CancelComplaintByAdmin, MarkComplaintDuplicate
from app.application.complaints.read import ListPossibleOriginals
from app.application.complaints.update import ComplaintCorrection, UpdateComplaint
from app.domain.complaints.enums import CancelReason, Priority, Severity

router = APIRouter(prefix="/admin/complaints", tags=["admin"])


class ComplaintUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=1)
    priority: Priority | None = None
    severity: Severity | None = None
    asset_id: UUID | None = Field(default=None, description="Only before a work order exists.")

    @model_validator(mode="after")
    def _something_to_change(self) -> Self:
        if self.priority is None and self.severity is None and self.asset_id is None:
            raise ValueError("send a priority, a severity, or an asset")
        return self


class AdminCancelBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason_code: Literal[CancelReason.ADMIN_DECISION, CancelReason.DUPLICATE]
    reason_text: Comment | None = Field(
        default=None, description="Required for `admin_decision`. The customer can read it."
    )
    duplicate_of_complaint_id: UUID | None = Field(
        default=None, description="Required for `duplicate`, and only allowed there."
    )
    expected_version: ComplaintVersion

    @model_validator(mode="after")
    def _fits_the_reason(self) -> Self:
        is_duplicate = self.reason_code is CancelReason.DUPLICATE
        if is_duplicate != (self.duplicate_of_complaint_id is not None):
            raise ValueError("duplicate_of_complaint_id is required for duplicate, and only there")
        if not is_duplicate and self.reason_text is None:
            raise ValueError("reason_text is required for admin_decision")
        return self


@router.patch("/{complaint_id}")
def update_complaint(
    complaint_id: UUID, body: ComplaintUpdate, actor: CurrentActor, uow: UnitOfWorkFactoryDep
) -> ComplaintItem:
    correction = ComplaintCorrection(
        expected_version=body.expected_version,
        priority=body.priority,
        severity=body.severity,
        asset_id=body.asset_id,
    )
    return ComplaintItem.of(UpdateComplaint(uow).execute(actor, complaint_id, correction))


@router.post("/{complaint_id}/cancel")
def cancel_complaint_as_admin(
    complaint_id: UUID,
    body: AdminCancelBody,
    actor: CurrentActor,
    uow: UnitOfWorkFactoryDep,
    idempotency_key: IdempotencyKey,
) -> CancelOut:
    """Also while a technician works on it, but not after their report."""
    if body.duplicate_of_complaint_id is not None:
        result = MarkComplaintDuplicate(uow).execute(
            actor,
            complaint_id,
            duplicate_of=body.duplicate_of_complaint_id,
            reason=body.reason_text,
            expected_version=body.expected_version,
            idempotency_key=idempotency_key,
        )
    else:
        result = CancelComplaintByAdmin(uow).execute(
            actor,
            complaint_id,
            reason=body.reason_text or "",
            expected_version=body.expected_version,
            idempotency_key=idempotency_key,
        )
    return CancelOut.of(result)


@router.get("/{complaint_id}/possible-originals")
def list_possible_originals(
    complaint_id: UUID,
    actor: CurrentActor,
    uow: UnitOfWorkFactoryDep,
    q: SearchText = None,
    cursor: str | None = None,
    limit: Limit = 25,
) -> ComplaintPage:
    """The complaints that this one can be a duplicate of, newest first."""
    rows = ListPossibleOriginals(uow).execute(
        actor, complaint_id, text=q, after_id=decode_cursor(cursor), limit=limit + 1
    )
    page = rows[:limit]
    return ComplaintPage(
        items=[ListedComplaintOut.of_listed(row) for row in page],
        next_cursor=encode_cursor(page[-1].id) if len(rows) > limit else None,
    )
