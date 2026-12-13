from datetime import datetime
from typing import Annotated, Self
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

from app.application.information_requests.ports import InformationRequestRecord
from app.domain.complaints.enums import ComplaintStatus
from app.domain.information_requests.enums import (
    FieldType,
    InformationRequestKind,
    InformationRequestStatus,
)
from app.domain.information_requests.rules import QuestionAction

AnswerValue = StrictBool | StrictInt | StrictFloat | StrictStr


class FieldDetails(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    key: str
    label: str
    type: FieldType
    required: bool
    hint: str | None
    options: list[str]


class InformationRequestDetails(BaseModel):
    id: UUID
    complaint_id: UUID
    complaint_reference: str
    work_order_id: UUID | None
    kind: InformationRequestKind
    prompt: str
    fields: list[FieldDetails]
    status: InformationRequestStatus
    due_at: datetime | None
    created_at: datetime
    allowed_actions: list[QuestionAction] = Field(
        description="What this person can do now. The app offers nothing else."
    )

    @classmethod
    def of(cls, request: InformationRequestRecord) -> Self:
        return cls(
            id=request.id,
            complaint_id=request.complaint_id,
            complaint_reference=request.complaint_reference,
            work_order_id=request.work_order_id,
            kind=request.kind,
            prompt=request.prompt,
            fields=[FieldDetails.model_validate(spec) for spec in request.fields],
            status=request.status,
            due_at=request.due_at,
            created_at=request.created_at,
            allowed_actions=list(request.allowed_actions),
        )


class InformationRequestPage(BaseModel):
    items: list[InformationRequestDetails]
    next_cursor: str | None


class AnswerSubmission(BaseModel):
    model_config = ConfigDict(extra="forbid")

    answers: dict[str, AnswerValue | None] = Field(max_length=50)
    evidence_ids: list[UUID] = Field(
        default_factory=list, description="Must be empty until files can be uploaded."
    )


class AnswerAccepted(BaseModel):
    id: UUID
    response_id: UUID
    status: InformationRequestStatus
    complaint_id: UUID
    complaint_status: ComplaintStatus


class RequestCancellation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)
    ] = Field(description="Saved in the audit log. The customer does not see it.")
