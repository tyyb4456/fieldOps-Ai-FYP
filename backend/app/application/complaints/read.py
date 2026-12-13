"""Complaint lists, details, and timelines, for everyone who may see the complaint."""

from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import ClassVar
from uuid import UUID

from app.application.complaints.ports import ComplaintRecord, ComplaintView, TimelineEntry
from app.application.context import ActorContext
from app.application.information_requests.ports import InformationRequestRecord
from app.application.permissions import READ_COMPLAINTS, Permission
from app.application.ports import UnitOfWork, UnitOfWorkFactory
from app.domain.approvals.enums import ApprovalStatus, ApprovalType
from app.domain.complaints.enums import ComplaintStatus
from app.domain.complaints.rules import ComplaintAction, allowed_actions, reopen_deadline
from app.domain.information_requests.enums import InformationRequestStatus
from app.domain.lifecycle import Party

MAX_OPEN_REQUESTS = 10


def _for_reader(actor: ActorContext, complaint: ComplaintRecord) -> ComplaintRecord:
    """The priority is for the people who plan the work. A customer does not see it."""
    staff = {Permission.COMPLAINT_READ_ALL, Permission.COMPLAINT_READ_ASSIGNED}
    return complaint if staff & actor.permissions else replace(complaint, priority=None)


class ListComplaints:
    required_permission: ClassVar[frozenset[Permission]] = READ_COMPLAINTS

    def __init__(self, open_unit_of_work: UnitOfWorkFactory) -> None:
        self._open_unit_of_work = open_unit_of_work

    def execute(
        self,
        actor: ActorContext,
        *,
        status: ComplaintStatus | None = None,
        after_id: UUID | None = None,
        limit: int,
    ) -> Sequence[ComplaintRecord]:
        actor.require_any(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            page = uow.lifecycle.page(status=status, after_id=after_id, limit=limit)
            return [_for_reader(actor, complaint) for complaint in page]


@dataclass(frozen=True, slots=True, kw_only=True)
class CancellationRequest:
    """What became of the customer's last request to cancel."""

    requested_at: datetime
    reason: str | None
    status: ApprovalStatus
    # The admin's comment, or why nobody had to decide any more.
    answer: str | None


@dataclass(frozen=True, slots=True, kw_only=True)
class ComplaintDetails:
    view: ComplaintView
    allowed_actions: Sequence[ComplaintAction]
    reopen_deadline: datetime | None
    open_requests: Sequence[InformationRequestRecord]
    # For the customer and for admins, not for technicians.
    cancellation_request: CancellationRequest | None


class GetComplaint:
    required_permission: ClassVar[frozenset[Permission]] = READ_COMPLAINTS

    def __init__(self, open_unit_of_work: UnitOfWorkFactory) -> None:
        self._open_unit_of_work = open_unit_of_work

    def execute(self, actor: ActorContext, complaint_id: UUID) -> ComplaintDetails:
        actor.require_any(self.required_permission)
        now = datetime.now(UTC)
        with self._open_unit_of_work(actor) as uow:
            view = uow.lifecycle.view(complaint_id)
            complaint = view.complaint
            deadline = reopen_deadline(
                complaint.status,
                complaint.completed_at,
                complaint.closed_by,
                window_days=uow.lifecycle.settings().reopen_window_days,
            )
            # A person can be an admin and a member of this account at the same time.
            parties = [
                party
                for party, applies in (
                    (Party.CUSTOMER, complaint.customer_account_id in actor.account_ids),
                    (Party.ADMIN, Permission.COMPLAINT_CANCEL in actor.permissions),
                )
                if applies
            ]
            actions = {
                action
                for party in parties
                for action in allowed_actions(
                    complaint.status,
                    party,
                    work_started=view.work_started,
                    reopen_until=deadline,
                    now=now,
                )
            }
            cancellation = self._cancellation_request(uow, complaint.id) if parties else None
            if cancellation is not None and cancellation.status is ApprovalStatus.PENDING:
                actions.discard(ComplaintAction.ASK_TO_CANCEL)
            return ComplaintDetails(
                view=replace(view, complaint=_for_reader(actor, complaint)),
                allowed_actions=[action for action in ComplaintAction if action in actions],
                reopen_deadline=deadline,
                open_requests=uow.information_requests.page(
                    status=InformationRequestStatus.OPEN,
                    complaint_id=complaint.id,
                    limit=MAX_OPEN_REQUESTS,
                )
                if Permission.INFORMATION_REQUEST_READ in actor.permissions
                else (),
                cancellation_request=cancellation,
            )

    def _cancellation_request(
        self, uow: UnitOfWork, complaint_id: UUID
    ) -> CancellationRequest | None:
        review = uow.reviews.latest(complaint_id, ApprovalType.CANCELLATION_REQUEST)
        if review is None:
            return None
        decision = uow.reviews.decision(review.id)
        return CancellationRequest(
            requested_at=review.created_at,
            reason=review.reason,
            status=review.status,
            answer=review.closed_reason if decision is None else decision.reason,
        )


class GetComplaintTimeline:
    required_permission: ClassVar[frozenset[Permission]] = READ_COMPLAINTS

    def __init__(self, open_unit_of_work: UnitOfWorkFactory) -> None:
        self._open_unit_of_work = open_unit_of_work

    def execute(
        self,
        actor: ActorContext,
        complaint_id: UUID,
        *,
        after_id: UUID | None = None,
        limit: int,
    ) -> Sequence[TimelineEntry]:
        actor.require_any(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            uow.lifecycle.get(complaint_id)  # Only for someone who may see the complaint.
            entries = uow.lifecycle.timeline(complaint_id, after_id=after_id, limit=limit)
        if Permission.COMPLAINT_READ_ALL in actor.permissions:
            return entries
        # Others learn that staff did it, but not who.
        return [
            entry if entry.by_customer else replace(entry, actor_name=None) for entry in entries
        ]
