"""Reviews and the decisions about them."""

from collections.abc import Collection, Mapping, Sequence
from dataclasses import fields
from typing import Any
from uuid import UUID

from sqlalchemy import case, func, select, text, tuple_
from sqlalchemy.orm import Session, aliased

from app.application.context import ActorContext
from app.application.reviews.ports import DecisionRecord, PendingReview, ReviewRecord
from app.domain.approvals.enums import ApprovalStatus, ApprovalType, DecisionOutcome
from app.domain.complaints.enums import Severity
from app.infrastructure.database.models import (
    ApprovalDecision,
    ApprovalRequest,
    Complaint,
    CustomerAccount,
    User,
)
from app.infrastructure.repositories.base import TenantRepository


def _record(row: ApprovalRequest) -> ReviewRecord:
    return ReviewRecord(**{f.name: getattr(row, f.name) for f in fields(ReviewRecord)})


class SqlReviewRepository:
    """Implements ``app.application.reviews.ports.ReviewRepository``."""

    def __init__(self, session: Session, actor: ActorContext) -> None:
        self._session = session
        self._actor = actor
        self._reviews = TenantRepository(ApprovalRequest, session, actor.organization_id)
        self._decisions = TenantRepository(ApprovalDecision, session, actor.organization_id)

    def get(self, review_id: UUID, *, lock: bool = False) -> ReviewRecord:
        return _record(self._reviews.get(review_id, for_update=lock))

    def next_version(self, complaint_id: UUID, approval_type: ApprovalType) -> int:
        # The caller holds the lock on the complaint.
        last = self._session.scalar(
            select(func.max(ApprovalRequest.version)).where(
                ApprovalRequest.organization_id == self._actor.organization_id,
                ApprovalRequest.complaint_id == complaint_id,
                ApprovalRequest.approval_type == approval_type,
            )
        )
        return (last or 0) + 1

    def insert(self, values: Mapping[str, object]) -> ReviewRecord:
        row = ApprovalRequest(
            **values,
            requested_by_type=self._actor.actor_type,
            requested_by_user_id=self._actor.user_id,
        )
        return _record(self._reviews.add(row))

    def change_status(
        self, review_id: UUID, status: ApprovalStatus, *, closed_reason: str | None = None
    ) -> ReviewRecord:
        row = self._reviews.get(review_id)
        row.status = status
        row.closed_reason = closed_reason
        self._session.flush()
        return _record(row)

    def link_assignment(self, review_id: UUID, assignment_id: UUID) -> None:
        self._reviews.get(review_id).technician_assignment_id = assignment_id
        self._session.flush()

    def open_one(self, complaint_id: UUID, approval_type: ApprovalType) -> ReviewRecord | None:
        row = self._session.scalars(
            self._reviews.query()
            .where(
                ApprovalRequest.complaint_id == complaint_id,
                ApprovalRequest.approval_type == approval_type,
                ApprovalRequest.status == ApprovalStatus.PENDING,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        ).one_or_none()
        return None if row is None else _record(row)

    def latest(self, complaint_id: UUID, approval_type: ApprovalType) -> ReviewRecord | None:
        row = self._session.scalars(
            self._reviews.query()
            .where(
                ApprovalRequest.complaint_id == complaint_id,
                ApprovalRequest.approval_type == approval_type,
            )
            .order_by(ApprovalRequest.version.desc())
            .limit(1)
        ).one_or_none()
        return None if row is None else _record(row)

    def for_submission(self, submission_id: UUID) -> ReviewRecord | None:
        row = self._session.scalars(
            self._reviews.query().where(
                ApprovalRequest.completion_submission_id == submission_id,
                ApprovalRequest.approval_type == ApprovalType.REPORT_REVIEW,
            )
        ).one_or_none()
        return None if row is None else _record(row)

    def add_decision(
        self, review_id: UUID, outcome: DecisionOutcome, *, reason: str | None
    ) -> DecisionRecord:
        if self._actor.user_id is None:
            raise RuntimeError("only a person decides a review")
        row = self._decisions.add(
            ApprovalDecision(
                approval_request_id=review_id,
                outcome=outcome,
                decided_by_user_id=self._actor.user_id,
                reason=reason,
            )
        )
        return self._decision(row)

    def decision(self, review_id: UUID) -> DecisionRecord | None:
        row = self._session.scalars(
            self._decisions.query().where(ApprovalDecision.approval_request_id == review_id)
        ).one_or_none()
        return None if row is None else self._decision(row)

    def assignment_rejections(self, work_order_id: UUID) -> Sequence[str | None]:
        approved = (
            select(func.max(ApprovalRequest.created_at))
            .where(
                ApprovalRequest.organization_id == self._actor.organization_id,
                ApprovalRequest.work_order_id == work_order_id,
                ApprovalRequest.approval_type == ApprovalType.ASSIGNMENT_REVIEW,
                ApprovalRequest.status == ApprovalStatus.APPROVED,
            )
            .scalar_subquery()
        )
        rows = self._session.execute(
            select(ApprovalDecision.reason)
            .join(ApprovalRequest, ApprovalRequest.id == ApprovalDecision.approval_request_id)
            .where(
                ApprovalRequest.organization_id == self._actor.organization_id,
                ApprovalRequest.work_order_id == work_order_id,
                ApprovalRequest.approval_type == ApprovalType.ASSIGNMENT_REVIEW,
                ApprovalRequest.status == ApprovalStatus.REJECTED,
                ApprovalRequest.created_at > func.coalesce(approved, text("'-infinity'")),
            )
            .order_by(ApprovalRequest.created_at, ApprovalRequest.version)
        ).scalars()
        return list(rows)

    def _decision(self, row: ApprovalDecision) -> DecisionRecord:
        return DecisionRecord(
            id=row.id,
            outcome=row.outcome,
            reason=row.reason,
            decided_by=self._session.get_one(User, row.decided_by_user_id).display_name,
            decided_at=row.created_at,
        )

    def pending_for(self, complaint_id: UUID) -> Sequence[ReviewRecord]:
        rows = self._session.scalars(
            self._reviews.query()
            .where(
                ApprovalRequest.complaint_id == complaint_id,
                ApprovalRequest.status == ApprovalStatus.PENDING,
            )
            .order_by(ApprovalRequest.created_at, ApprovalRequest.id)
        )
        return [_record(row) for row in rows]

    def count_pending(self) -> Mapping[ApprovalType, int]:
        rows = self._session.execute(
            self._reviews.query()
            .with_only_columns(ApprovalRequest.approval_type, func.count())
            .where(ApprovalRequest.status == ApprovalStatus.PENDING)
            .group_by(ApprovalRequest.approval_type)
        )
        return {approval_type: number for approval_type, number in rows}

    def pending(
        self, types: Collection[ApprovalType], *, after_id: UUID | None, limit: int
    ) -> Sequence[PendingReview]:
        organization_id = self._actor.organization_id
        statement = (
            select(ApprovalRequest, Complaint, CustomerAccount.name)
            .join(Complaint, Complaint.id == ApprovalRequest.complaint_id)
            .join(CustomerAccount, CustomerAccount.id == Complaint.customer_account_id)
            .where(
                ApprovalRequest.organization_id == organization_id,
                Complaint.organization_id == organization_id,
                ApprovalRequest.status == ApprovalStatus.PENDING,
                ApprovalRequest.approval_type.in_(types),
            )
        )
        order = _order(ApprovalRequest, Complaint)
        if after_id is not None:
            review, complaint = aliased(ApprovalRequest), aliased(Complaint)
            # Also finds the place of a review that was decided since the last page.
            position = (
                select(*_order(review, complaint))
                .join(complaint, complaint.id == review.complaint_id)
                .where(review.organization_id == organization_id, review.id == after_id)
                .scalar_subquery()
            )
            statement = statement.where(tuple_(*order) > position)
        return [
            PendingReview(
                review=_record(review),
                complaint_reference=complaint.reference,
                complaint_status=complaint.status,
                severity=complaint.severity,
                priority=complaint.priority,
                description=complaint.description,
                account_name=account_name,
            )
            for review, complaint, account_name in self._session.execute(
                statement.order_by(*order).limit(limit)
            )
        ]


def _order(review: type[ApprovalRequest], complaint: type[Complaint]) -> tuple[Any, ...]:
    is_urgent = (review.approval_type == ApprovalType.COMPLAINT_REVIEW) & (
        func.coalesce(complaint.severity == Severity.SAFETY_RISK, False)
    )
    return case((is_urgent, 0), else_=1), review.created_at, review.id
