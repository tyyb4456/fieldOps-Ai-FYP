"""Telling people that something happened (ADR 0015, decisions 11 to 13).

Only use cases call this, in the transaction of the change, as with the cards of the chat. So
nobody hears of a change that was rolled back, and no event needs a second consumer. Who hears
of what is in ``app.domain.notifications.rules``.
"""

from uuid import UUID

from app.application.information_requests.ports import InformationRequestRecord
from app.application.notifications.email_events import ask_for_email
from app.application.notifications.ports import NewNotification
from app.application.ports import UnitOfWork
from app.application.reviews.ports import ReviewRecord
from app.application.work_orders.ports import AssignmentRecord, BlockerRecord
from app.domain.approvals.enums import ApprovalStatus, ApprovalType
from app.domain.complaints.enums import ComplaintStatus
from app.domain.lifecycle import Operation, Party
from app.domain.notifications.emails import EMAILED, wants_email
from app.domain.notifications.enums import NotificationType
from app.domain.notifications.rules import QUESTIONS, REMINDERS, ROLES, for_review, for_status
from app.domain.organizations.enums import Role


def _tell(uow: UnitOfWork, new: NewNotification, *, only_to: UUID | None = None) -> None:
    """In the app, and some of them also by email. The email is only saved here: a worker sends
    it later, so a provider that is down stops nobody's work."""
    told = uow.notifications.add(new, only_to=only_to)
    if not told or new.type not in EMAILED:
        return
    about = uow.emails.about(told[0].complaint_id)
    for one in told:
        if wants_email(
            new.type,
            is_reporter=one.recipient_user_id == about.reported_by_user_id,
            safety_risk=about.safety_risk,
        ):
            ask_for_email(uow, uow.emails.add(one.id))


def notify_status(
    uow: UnitOfWork,
    complaint_id: UUID,
    history_id: UUID,
    status: ComplaintStatus,
    operation: Operation,
    party: Party,
) -> None:
    for type_ in for_status(status, operation, party):
        _tell(uow, NewNotification(type=type_, source_id=history_id, complaint_id=complaint_id))


def notify_review(uow: UnitOfWork, review: ReviewRecord, operation: Operation) -> None:
    """A new review waits for the admins."""
    type_ = for_review(review.approval_type, operation)
    if type_ is not None:
        _tell(
            uow,
            NewNotification(
                type=type_,
                source_id=review.id,
                complaint_id=review.complaint_id,
                work_order_id=review.work_order_id,
                review_id=review.id,
            ),
        )


def notify_refusal(uow: UnitOfWork, review: ReviewRecord, status: ApprovalStatus) -> None:
    """The complaint does not move when a request to cancel is refused, so ``notify_status``
    says nothing about it."""
    if (
        review.approval_type is ApprovalType.CANCELLATION_REQUEST
        and status is ApprovalStatus.REJECTED
    ):
        _tell(
            uow,
            NewNotification(
                type=NotificationType.CANCELLATION_REFUSED,
                source_id=review.id,
                complaint_id=review.complaint_id,
            ),
        )


def notify_question(uow: UnitOfWork, question: InformationRequestRecord) -> None:
    type_ = QUESTIONS[question.kind]
    for_customers = ROLES[type_] is Role.CUSTOMER
    _tell(
        uow,
        NewNotification(
            type=type_,
            source_id=question.id,
            complaint_id=question.complaint_id,
            work_order_id=None if for_customers else question.work_order_id,
        ),
        # Everybody of the customer account can answer. A technician answers alone.
        only_to=None if for_customers else question.addressee_user_id,
    )


def notify_reminder(uow: UnitOfWork, question: InformationRequestRecord) -> None:
    """The same people as for the question."""
    _tell(
        uow,
        NewNotification(
            type=REMINDERS[question.kind],
            source_id=question.id,
            complaint_id=question.complaint_id,
        ),
    )


def notify_technician(
    uow: UnitOfWork, assignment: AssignmentRecord, type_: NotificationType
) -> None:
    _tell(
        uow,
        NewNotification(
            type=type_, source_id=assignment.id, work_order_id=assignment.work_order_id
        ),
        only_to=assignment.technician_user_id,
    )


def notify_blocker(
    uow: UnitOfWork, blocker: BlockerRecord, *, complaint_id: UUID, work_order_id: UUID
) -> None:
    _tell(
        uow,
        NewNotification(
            type=NotificationType.JOB_BLOCKED,
            source_id=blocker.id,
            complaint_id=complaint_id,
            work_order_id=work_order_id,
        ),
    )
