"""The numbers on an admin's first screen (Doc 09 §25.1)."""

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field

from app.api.dependencies.context import CurrentActor, UnitOfWorkFactoryDep
from app.application.operations.summary import GetOperationsSummary
from app.domain.approvals.enums import ApprovalType
from app.domain.complaints.enums import ComplaintStatus

router = APIRouter(prefix="/admin/operations", tags=["admin"])


class OperationsSummaryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    pending_reviews: dict[ApprovalType, int]
    complaints: dict[ComplaintStatus, int] = Field(description="Every status, also with 0.")
    open_complaints: int
    open_safety_risks: int


@router.get("/summary")
def get_operations_summary(actor: CurrentActor, uow: UnitOfWorkFactoryDep) -> OperationsSummaryOut:
    return OperationsSummaryOut.model_validate(GetOperationsSummary(uow).execute(actor))
