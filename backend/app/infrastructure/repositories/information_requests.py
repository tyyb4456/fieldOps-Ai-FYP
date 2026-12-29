"""Information requests, limited to what the actor may see (Doc 04 §7)."""

from collections.abc import Collection, Mapping, Sequence
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import ColumnElement, Select, and_, false, or_, select, tuple_
from sqlalchemy.orm import Session, sessionmaker

from app.application.context import ActorContext
from app.application.information_requests.ports import (
    AnsweredQuestion,
    InformationRequestRecord,
    NewInformationRequest,
    OpenQuestion,
)
from app.application.permissions import ALL_COMPLAINTS
from app.common.exceptions import NotFoundError
from app.domain.information_requests.enums import (
    FieldType,
    InformationRequestKind,
    InformationRequestStatus,
    SubmittedVia,
)
from app.domain.information_requests.fields import FieldSpec
from app.domain.organizations.enums import Role
from app.infrastructure.database.errors import translate_database_error
from app.infrastructure.database.models import (
    Complaint,
    InformationRequest,
    InformationResponse,
    User,
    WorkOrder,
)
from app.infrastructure.repositories.base import TenantRepository
from app.infrastructure.repositories.operations import ComplaintRepository, WorkOrderRepository


def _stored(spec: FieldSpec) -> dict[str, Any]:
    stored: dict[str, Any] = {
        "key": spec.key,
        "label": spec.label,
        "type": spec.type,
        "required": spec.required,
    }
    if spec.hint is not None:
        stored["hint"] = spec.hint
    if spec.options:
        stored["options"] = list(spec.options)
    return stored


def _spec(stored: Mapping[str, Any]) -> FieldSpec:
    return FieldSpec(
        key=stored["key"],
        label=stored["label"],
        type=FieldType(stored.get("type", FieldType.STRING)),
        required=stored.get("required", True),
        hint=stored.get("hint"),
        options=tuple(stored.get("options", ())),
    )


class SqlInformationRequestRepository:
    """Implements ``app.application.information_requests.ports.InformationRequestRepository``."""

    def __init__(self, session: Session, actor: ActorContext) -> None:
        self._session = session
        self._actor = actor
        self._requests = TenantRepository(InformationRequest, session, actor.organization_id)
        self._responses = TenantRepository(InformationResponse, session, actor.organization_id)
        self._complaints = ComplaintRepository(session, actor)
        self._work_orders = WorkOrderRepository(session, actor)

    def _visible(self) -> Select[InformationRequest]:
        """Only for complaints the actor may see, and of those only the requests that are for
        them. A technician who was released no longer sees the complaint, nor its requests."""
        visible = self._complaints.query().with_only_columns(Complaint.id)
        statement = self._requests.query().where(InformationRequest.complaint_id.in_(visible))
        if ALL_COMPLAINTS & self._actor.permissions:
            return statement
        return statement.where(or_(self._for(Role.CUSTOMER), self._for(Role.TECHNICIAN)))

    def _for(self, role: Role) -> ColumnElement[bool]:
        """What the actor must answer in this role."""
        if role is Role.CUSTOMER:
            own_accounts = select(Complaint.id).where(
                Complaint.organization_id == self._actor.organization_id,
                Complaint.customer_account_id.in_(self._actor.account_ids),
            )
            return and_(
                InformationRequest.addressee_role == Role.CUSTOMER,
                InformationRequest.complaint_id.in_(own_accounts),
            )
        if role is Role.TECHNICIAN:
            return and_(
                InformationRequest.addressee_role == Role.TECHNICIAN,
                InformationRequest.addressee_user_id == self._actor.user_id,
                # They may still see the complaint because of an earlier job.
                InformationRequest.work_order_id.in_(
                    self._work_orders.query().with_only_columns(WorkOrder.id)
                ),
            )
        return false()  # Nobody asks an admin.

    def _find(self, request_id: UUID, *, lock: bool = False) -> InformationRequest:
        statement = self._visible().where(InformationRequest.id == request_id)
        if lock:
            statement = statement.with_for_update().execution_options(populate_existing=True)
        row = self._session.scalars(statement).one_or_none()
        if row is None:
            raise NotFoundError()
        return row

    def get(self, request_id: UUID, *, lock: bool = False) -> InformationRequestRecord:
        return self._record(self._find(request_id, lock=lock))

    def visible(self, request_ids: Collection[UUID]) -> Mapping[UUID, InformationRequestRecord]:
        if not request_ids:
            return {}
        rows = self._session.scalars(self._visible().where(InformationRequest.id.in_(request_ids)))
        return {record.id: record for record in self._records(rows.all())}

    def insert(self, request: NewInformationRequest) -> InformationRequestRecord:
        return self._record(
            self._requests.add(
                InformationRequest(
                    complaint_id=request.complaint_id,
                    work_order_id=request.work_order_id,
                    kind=request.kind,
                    addressee_user_id=request.addressee_user_id,
                    addressee_role=request.addressee_role,
                    requested_by_type=self._actor.actor_type,
                    requested_by_user_id=self._actor.user_id,
                    source=request.source,
                    approval_request_id=request.approval_request_id,
                    completion_submission_id=request.completion_submission_id,
                    prompt=request.prompt,
                    fields=[_stored(spec) for spec in request.fields],
                    due_at=request.due_at,
                )
            )
        )

    def change_status(
        self, request_id: UUID, status: InformationRequestStatus
    ) -> InformationRequestRecord:
        row = self._find(request_id)
        row.status = status
        self._session.flush()
        return self._record(row)

    def mark_reminded(self, request_id: UUID) -> None:
        row = self._find(request_id)
        row.reminder_count += 1
        row.last_reminder_at = datetime.now(UTC)
        self._session.flush()

    def add_response(
        self,
        request: InformationRequestRecord,
        *,
        answers: Mapping[str, object],
        submitted_via: SubmittedVia,
        evidence_ids: Sequence[UUID] = (),
    ) -> UUID:
        if self._actor.user_id is None:
            raise RuntimeError("only a person answers")
        return self._responses.add(
            InformationResponse(
                information_request_id=request.id,
                request_version=request.version,
                submitted_by_user_id=self._actor.user_id,
                submitted_via=submitted_via,
                answers=dict(answers),
                evidence_item_ids=[str(evidence_id) for evidence_id in evidence_ids],
            )
        ).id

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
        statement = self._visible()
        if status is not None:
            statement = statement.where(InformationRequest.status == status)
        if complaint_id is not None:
            statement = statement.where(InformationRequest.complaint_id == complaint_id)
        if work_order_id is not None:
            statement = statement.where(InformationRequest.work_order_id == work_order_id)
        if addressee is not None:
            statement = statement.where(self._for(addressee))
        if after_id is not None:
            position = (
                select(InformationRequest.created_at, InformationRequest.id)
                .where(
                    InformationRequest.organization_id == self._actor.organization_id,
                    InformationRequest.id == after_id,
                )
                .correlate(None)
                .scalar_subquery()
            )
            statement = statement.where(
                tuple_(InformationRequest.created_at, InformationRequest.id) > position
            )
        rows = self._session.scalars(
            statement.order_by(InformationRequest.created_at, InformationRequest.id).limit(limit)
        )
        return self._records(rows.all())

    def answered(
        self, complaint_id: UUID, kind: InformationRequestKind
    ) -> Sequence[AnsweredQuestion]:
        return self._answered(
            InformationRequest.complaint_id == complaint_id, InformationRequest.kind == kind
        )

    def answers_to(self, request_ids: Collection[UUID]) -> Mapping[UUID, AnsweredQuestion]:
        if not request_ids:
            return {}
        found = self._answered(InformationRequest.id.in_(request_ids))
        return {answered.request_id: answered for answered in found}

    def _answered(self, *conditions: ColumnElement[bool]) -> Sequence[AnsweredQuestion]:
        visible = self._visible().where(*conditions)
        rows = self._session.execute(
            visible.with_only_columns(InformationRequest, InformationResponse, User.display_name)
            .join(
                InformationResponse,
                InformationResponse.information_request_id == InformationRequest.id,
            )
            .join(User, User.id == InformationResponse.submitted_by_user_id)
            .order_by(InformationResponse.created_at)
        )
        return [
            AnsweredQuestion(
                request_id=request.id,
                prompt=request.prompt,
                fields=[_spec(stored) for stored in request.fields],
                answers=response.answers,
                answered_by=name,
                answered_at=response.created_at,
            )
            for request, response, name in rows
        ]

    def _record(self, row: InformationRequest) -> InformationRequestRecord:
        return self._records([row])[0]

    def _records(self, rows: Sequence[InformationRequest]) -> Sequence[InformationRequestRecord]:
        """Asks for the complaints of all of them at once."""
        if not rows:
            return []
        complaints = {
            complaint_id: (reference, account_id)
            for complaint_id, reference, account_id in self._session.execute(
                select(Complaint.id, Complaint.reference, Complaint.customer_account_id).where(
                    Complaint.organization_id == self._actor.organization_id,
                    Complaint.id.in_({row.complaint_id for row in rows}),
                )
            )
        }
        return [_record(row, *complaints[row.complaint_id]) for row in rows]


def _record(row: InformationRequest, reference: str, account_id: UUID) -> InformationRequestRecord:
    return InformationRequestRecord(
        id=row.id,
        complaint_id=row.complaint_id,
        complaint_reference=reference,
        customer_account_id=account_id,
        work_order_id=row.work_order_id,
        kind=row.kind,
        addressee_user_id=row.addressee_user_id,
        addressee_role=row.addressee_role,
        approval_request_id=row.approval_request_id,
        completion_submission_id=row.completion_submission_id,
        prompt=row.prompt,
        fields=[_spec(stored) for stored in row.fields],
        status=row.status,
        version=row.version,
        due_at=row.due_at,
        created_at=row.created_at,
        reminder_count=row.reminder_count,
    )


class SqlQuestionDirectory:
    """Implements ``app.application.information_requests.ports.QuestionDirectory``."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    def never_reminded(
        self, *, created_before: datetime, after: OpenQuestion | None, limit: int
    ) -> Sequence[OpenQuestion]:
        position = (InformationRequest.created_at, InformationRequest.id)
        statement = select(
            InformationRequest.id, InformationRequest.organization_id, InformationRequest.created_at
        ).where(
            InformationRequest.status == InformationRequestStatus.OPEN,
            InformationRequest.addressee_role == Role.CUSTOMER,
            InformationRequest.reminder_count == 0,
            InformationRequest.created_at <= created_before,
        )
        if after is not None:
            statement = statement.where(tuple_(*position) > (after.created_at, after.id))
        try:
            with self._session_factory() as session:
                rows = session.execute(statement.order_by(*position).limit(limit)).all()
        except Exception as error:
            if (translated := translate_database_error(error)) is not None:
                raise translated from error
            raise
        return [
            OpenQuestion(id=id_, organization_id=organization_id, created_at=created_at)
            for id_, organization_id, created_at in rows
        ]
