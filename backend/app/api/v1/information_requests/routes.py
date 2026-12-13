"""Questions to a person, and their answers (Doc 09 §10.5)."""

from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Query, status

from app.api.dependencies.context import CurrentActor, IdempotencyKey, UnitOfWorkFactoryDep
from app.api.pagination import decode_cursor, encode_cursor
from app.api.v1.information_requests.schemas import (
    AnswerAccepted,
    AnswerSubmission,
    InformationRequestDetails,
    InformationRequestPage,
    RequestCancellation,
)
from app.application.information_requests.answer import (
    CancelInformationRequest,
    GetInformationRequest,
    ListInformationRequests,
    SubmitInformationResponse,
)
from app.domain.information_requests.enums import InformationRequestStatus
from app.domain.organizations.enums import Role

router = APIRouter(prefix="/information-requests", tags=["information requests"])


@router.get("")
def list_information_requests(
    actor: CurrentActor,
    uow: UnitOfWorkFactoryDep,
    status: InformationRequestStatus | None = None,
    addressee: Literal[Role.CUSTOMER, Role.TECHNICIAN] | None = None,
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
) -> InformationRequestPage:
    """Oldest first. Admins see all of the organization, others only what is for them.
    `addressee` limits the list to what the person must answer in this role."""
    rows = ListInformationRequests(uow).execute(
        actor,
        status=status,
        addressee=addressee,
        after_id=decode_cursor(cursor),
        limit=limit + 1,
    )
    page = rows[:limit]
    return InformationRequestPage(
        items=[InformationRequestDetails.of(row) for row in page],
        next_cursor=encode_cursor(page[-1].id) if len(rows) > limit else None,
    )


@router.get("/{request_id}")
def get_information_request(
    request_id: UUID, actor: CurrentActor, uow: UnitOfWorkFactoryDep
) -> InformationRequestDetails:
    return InformationRequestDetails.of(GetInformationRequest(uow).execute(actor, request_id))


@router.post("/{request_id}/responses", status_code=status.HTTP_201_CREATED)
def submit_response(
    request_id: UUID,
    body: AnswerSubmission,
    actor: CurrentActor,
    uow: UnitOfWorkFactoryDep,
    idempotency_key: IdempotencyKey,
) -> AnswerAccepted:
    """Returns `422 MISSING_FIELDS` when a required answer is missing. Nothing is stored then."""
    result = SubmitInformationResponse(uow).execute(
        actor,
        request_id,
        body.answers,
        evidence_ids=body.evidence_ids,
        idempotency_key=idempotency_key,
    )
    return AnswerAccepted(
        id=result.request_id,
        response_id=result.response_id,
        status=result.status,
        complaint_id=result.complaint_id,
        complaint_status=result.complaint_status,
    )


@router.post("/{request_id}/cancel")
def cancel_information_request(
    request_id: UUID,
    body: RequestCancellation,
    actor: CurrentActor,
    uow: UnitOfWorkFactoryDep,
    idempotency_key: IdempotencyKey,
) -> InformationRequestDetails:
    """After a question to the customer, the complaint comes back for review."""
    return InformationRequestDetails.of(
        CancelInformationRequest(uow).execute(
            actor, request_id, reason=body.reason, idempotency_key=idempotency_key
        )
    )
