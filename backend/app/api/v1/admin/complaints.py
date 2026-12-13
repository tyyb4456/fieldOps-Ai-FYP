"""What an admin corrects on a complaint (Doc 09 §10.6)."""

from typing import Self
from uuid import UUID

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.api.dependencies.context import CurrentActor, UnitOfWorkFactoryDep
from app.api.v1.complaints.schemas import ComplaintItem
from app.application.complaints.update import ComplaintCorrection, UpdateComplaint
from app.domain.complaints.enums import Priority, Severity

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
