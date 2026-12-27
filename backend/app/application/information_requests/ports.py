"""Persistence of questions and answers (Doc 03 §4.16)."""

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from uuid import UUID

from app.domain.information_requests.enums import (
    InformationRequestKind,
    InformationRequestSource,
    InformationRequestStatus,
    SubmittedVia,
)
from app.domain.information_requests.fields import Answers, FieldSpec
from app.domain.information_requests.rules import QuestionAction
from app.domain.organizations.enums import Role


@dataclass(frozen=True, slots=True, kw_only=True)
class InformationRequestRecord:
    id: UUID
    complaint_id: UUID
    complaint_reference: str
    customer_account_id: UUID
    work_order_id: UUID | None
    kind: InformationRequestKind
    addressee_user_id: UUID
    addressee_role: Role
    approval_request_id: UUID | None
    completion_submission_id: UUID | None
    prompt: str
    fields: Sequence[FieldSpec]
    status: InformationRequestStatus
    version: int
    due_at: datetime | None
    created_at: datetime
    reminder_count: int = 0
    # Filled in for the person who reads it, by ``for_reader``.
    allowed_actions: Sequence[QuestionAction] = ()


@dataclass(frozen=True, slots=True, kw_only=True)
class NewInformationRequest:
    complaint_id: UUID
    kind: InformationRequestKind
    source: InformationRequestSource
    addressee_user_id: UUID
    addressee_role: Role
    prompt: str
    fields: Sequence[FieldSpec]
    work_order_id: UUID | None = None
    # Exactly one of the two: what caused the question.
    approval_request_id: UUID | None = None
    completion_submission_id: UUID | None = None
    due_at: datetime | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class AnsweredQuestion:
    request_id: UUID
    prompt: str
    fields: Sequence[FieldSpec]
    answers: Answers
    answered_by: str
    answered_at: datetime


class InformationRequestRepository(Protocol):
    """Returns only requests the actor may see: their own accounts' or their own (Doc 04 §7)."""

    def get(self, request_id: UUID, *, lock: bool = False) -> InformationRequestRecord: ...

    def visible(self, request_ids: Collection[UUID]) -> Mapping[UUID, InformationRequestRecord]:
        """Those of them that the actor may see."""
        ...

    def insert(self, request: NewInformationRequest) -> InformationRequestRecord:
        """Only ``app.application.information_requests.ask`` calls this, which also posts the
        card."""
        ...

    def change_status(
        self, request_id: UUID, status: InformationRequestStatus
    ) -> InformationRequestRecord: ...

    def mark_reminded(self, request_id: UUID) -> None:
        """Nobody is reminded of the same question a second time."""
        ...

    def add_response(
        self,
        request: InformationRequestRecord,
        *,
        answers: Mapping[str, object],
        submitted_via: SubmittedVia,
        evidence_ids: Sequence[UUID] = (),
    ) -> UUID:
        """The person who answers is the actor of the unit of work."""
        ...

    def page(
        self,
        *,
        status: InformationRequestStatus | None,
        complaint_id: UUID | None = None,
        work_order_id: UUID | None = None,
        addressee: Role | None = None,
        after_id: UUID | None = None,
        limit: int,
    ) -> Sequence[InformationRequestRecord]:
        """Oldest first. ``addressee``: only what the actor must answer in this role."""
        ...

    def answered(
        self, complaint_id: UUID, kind: InformationRequestKind
    ) -> Sequence[AnsweredQuestion]:
        """Oldest first."""
        ...

    def answers_to(self, request_ids: Collection[UUID]) -> Mapping[UUID, AnsweredQuestion]:
        """Without the questions that have no answer or that the actor may not see."""
        ...


@dataclass(frozen=True, slots=True, kw_only=True)
class OpenQuestion:
    id: UUID
    organization_id: UUID
    created_at: datetime


class QuestionDirectory(Protocol):
    """Looks at all organizations, but gives out only IDs."""

    def never_reminded(
        self, *, created_before: datetime, after: OpenQuestion | None, limit: int
    ) -> Sequence[OpenQuestion]:
        """Open questions to customers, the oldest first."""
        ...
