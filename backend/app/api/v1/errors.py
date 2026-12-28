"""The error envelope (Doc 09 §7) as the OpenAPI document shows it.

``app/api/errors.py`` builds the responses. A test checks real responses against these models.
"""

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.api.v1.complaints.schemas import SimilarComplaintOut
from app.domain.knowledge.documents import TextWarning


class FieldProblem(BaseModel):
    field: str = Field(
        description="As it was sent. Parts of a query or a header start with `query.` or `header.`."
    )
    problem: str


class ErrorDetails(BaseModel):
    """Which of these are there depends on ``code``. More may follow."""

    model_config = ConfigDict(extra="allow")

    fields: list[FieldProblem] | None = Field(
        default=None, description="Every error about an input names its fields here."
    )
    missing_fields: list[str] | None = None
    current_status: str | None = None
    current_version: int | None = Field(default=None, description="With `STALE_VERSION`.")
    work_orders: list[str] | None = Field(
        default=None, description="With `TECHNICIAN_HAS_OPEN_ASSIGNMENTS`: their references."
    )
    candidates: list[SimilarComplaintOut] | None = Field(
        default=None, description="With `POSSIBLE_DUPLICATE`."
    )
    review_id: UUID | None = Field(
        default=None, description="With `CANCELLATION_ALREADY_REQUESTED`."
    )
    document_id: UUID | None = Field(
        default=None, description="With `DUPLICATE_DOCUMENT`: the document that has this file."
    )
    warnings: list[TextWarning] | None = Field(
        default=None, description="With `WARNINGS_NOT_ACCEPTED`: what to confirm."
    )
    completed_at: datetime | None = Field(default=None, description="With `REOPEN_WINDOW_CLOSED`.")
    remaining: int | None = Field(
        default=None, description="With `RATE_LIMITED`: how many more are possible now."
    )
    retry_after_seconds: int | None = Field(
        default=None,
        description="With `RATE_LIMITED` and `VERY_BUSY`: when to try again. Also in the header"
        " `Retry-After`.",
    )
    run_id: UUID | None = Field(
        default=None, description="With `RUN_IN_PROGRESS`: the answer that is being written."
    )
    window_days: int | None = Field(default=None, description="With `REOPEN_WINDOW_CLOSED`.")
    hint: Literal["follow_up"] | None = Field(
        default=None, description="A new complaint can follow up the finished one."
    )


class ErrorBody(BaseModel):
    code: str
    message: str = Field(description="Safe to show to a person.")
    details: ErrorDetails
    request_id: str | None


class ErrorResponse(BaseModel):
    error: ErrorBody


_MEANINGS = {
    400: "The request could not be read, has an unknown field, or needs an organization.",
    401: "Nobody is signed in.",
    403: "This person may not do this.",
    404: "It does not exist, or this person may not see it.",
    409: "The record has changed, or its status does not allow this.",
    422: "Some of the information is not valid.",
    429: "Too many requests in a short time. Try again later.",
    503: "Something that is needed cannot be reached. Try again. With `VERY_BUSY`, too many people"
    " use the app right now, and nothing was done.",
}

ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    status: {"model": ErrorResponse, "description": meaning}
    for status, meaning in _MEANINGS.items()
}
for _status in (429, 503):
    ERROR_RESPONSES[_status]["headers"] = {
        "Retry-After": {"description": "In seconds.", "schema": {"type": "integer"}}
    }
