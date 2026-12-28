"""Reporting a problem, and the check whether it was reported before (Doc 03 §4.18)."""

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import ClassVar
from uuid import UUID

from app.application.complaints.ports import AssetFacts, ComplaintRecord
from app.application.context import ActorContext
from app.application.lifecycle import create_complaint, open_review
from app.application.limits import Limited
from app.application.permissions import Permission
from app.application.ports import UnitOfWork, UnitOfWorkFactory
from app.common.exceptions import (
    ComplaintStateError,
    InvalidInputError,
    NotFoundError,
    PossibleDuplicateError,
)
from app.domain.approvals.enums import ApprovalType, ReviewKind
from app.domain.complaints.enums import ComplaintStatus, Priority, RelationKind, Severity
from app.domain.complaints.rules import (
    ComplaintAction,
    MatchReason,
    allowed_actions,
    check_description,
    check_symptoms,
    match_reason,
    reopen_deadline,
)
from app.domain.lifecycle import Operation, Party

MAX_CANDIDATES = 5
SHORT_DESCRIPTION = 200
_INSTEAD_OF_A_NEW_ONE = (
    ComplaintAction.ADD_NOTE,
    ComplaintAction.REOPEN,
    ComplaintAction.REPORT_AGAIN,
)


@dataclass(frozen=True, slots=True, kw_only=True)
class SimilarComplaint:
    complaint_id: UUID
    reference: str
    status: ComplaintStatus
    created_at: datetime
    description: str
    match_reason: MatchReason
    allowed_actions: Sequence[ComplaintAction]


def find_similar(
    uow: UnitOfWork, account_id: UUID, asset_id: UUID, *, now: datetime
) -> list[SimilarComplaint]:
    """Newest first. Offers only what helps here: add a note to it, reopen it, or follow it
    up with the new complaint."""
    window_days = uow.lifecycle.settings().reopen_window_days
    similar = []
    for complaint in uow.lifecycle.same_asset(account_id, asset_id):
        reason = match_reason(
            complaint.status, complaint.completed_at, window_days=window_days, now=now
        )
        if reason is None:
            continue
        actions = allowed_actions(
            complaint.status,
            Party.CUSTOMER,
            work_started=False,
            reopen_until=reopen_deadline(
                complaint.status,
                complaint.completed_at,
                complaint.closed_by,
                window_days=window_days,
            ),
            now=now,
        )
        similar.append(
            SimilarComplaint(
                complaint_id=complaint.id,
                reference=complaint.reference,
                status=complaint.status,
                created_at=complaint.created_at,
                description=complaint.description[:SHORT_DESCRIPTION],
                match_reason=reason,
                allowed_actions=[action for action in actions if action in _INSTEAD_OF_A_NEW_ONE],
            )
        )
    return similar[:MAX_CANDIDATES]


def own_asset(
    uow: UnitOfWork, actor: ActorContext, asset_id: UUID, *, lock: bool = False
) -> AssetFacts:
    asset = uow.lifecycle.find_asset(asset_id, lock=lock)
    if asset is None or asset.customer_account_id not in actor.account_ids:
        # Another customer's asset looks the same as one that does not exist.
        raise NotFoundError()
    return asset


class CheckSimilarComplaints:
    """Used by the customer's chat before it reports a problem. The result may be empty."""

    required_permission: ClassVar[Permission] = Permission.COMPLAINT_CREATE

    def __init__(self, open_unit_of_work: UnitOfWorkFactory) -> None:
        self._open_unit_of_work = open_unit_of_work

    def execute(self, actor: ActorContext, asset_id: UUID | None) -> list[SimilarComplaint]:
        actor.require(self.required_permission)
        if asset_id is None:
            return []
        with self._open_unit_of_work(actor) as uow:
            asset = own_asset(uow, actor, asset_id)
            return find_similar(uow, asset.customer_account_id, asset.id, now=datetime.now(UTC))


@dataclass(frozen=True, slots=True, kw_only=True)
class NewComplaint:
    description: str
    asset_id: UUID | None = None
    # Only needed without an asset, by a person who belongs to several accounts.
    customer_account_id: UUID | None = None
    symptoms: Mapping[str, object] = field(default_factory=dict)
    severity: Severity | None = None
    # Another problem than every similar complaint, also one that the person has not seen.
    confirm_not_duplicate: bool = False
    # Another problem than these. A new similar complaint still stops it.
    different_from: Collection[UUID] = ()
    follow_up_of_complaint_id: UUID | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class CreatedComplaint:
    complaint_id: UUID
    reference: str
    status: ComplaintStatus
    created_at: datetime


# --- One report, inside the transaction of the caller -----------------------------------------


def lock_for_report(uow: UnitOfWork, actor: ActorContext, new: NewComplaint) -> UUID:
    """Checks whose equipment and account it is, and locks them. Returns the account.

    Always in this order: the account, the equipment, the earlier complaint. Who also needs a
    conversation locks it afterwards.
    """
    account_id = _account(uow, actor, new)
    # Two reports of one account run one after another, so the second one finds the first.
    if not uow.lifecycle.lock_account(account_id):
        raise InvalidInputError("This customer account is not active.")
    if new.asset_id is not None and not own_asset(uow, actor, new.asset_id, lock=True).active:
        raise InvalidInputError("This asset is no longer in use.", details={"field": "asset_id"})
    if new.follow_up_of_complaint_id is not None:
        earlier = uow.lifecycle.get(new.follow_up_of_complaint_id, lock=True)
        if earlier.customer_account_id != account_id:
            raise NotFoundError()
        if earlier.status is not ComplaintStatus.COMPLETED:
            raise ComplaintStateError(
                "Only a completed complaint can have a follow-up.",
                details={"current_status": earlier.status},
            )
    return account_id


def report_problem(
    uow: UnitOfWork, actor: ActorContext, new: NewComplaint, *, conversation_id: UUID | None = None
) -> ComplaintRecord:
    """The complaint, its history, its review, the audit and outbox events. The form and the
    card in a chat both end here. ``conversation_id``: the chat in which it was reported."""
    description = check_description(new.description)
    symptoms = check_symptoms(new.symptoms)
    account_id = lock_for_report(uow, actor, new)
    if new.asset_id is not None and not new.confirm_not_duplicate:
        _refuse_duplicate(uow, account_id, new.asset_id, new)

    complaint = create_complaint(
        uow,
        {
            "reference": uow.lifecycle.next_reference("FO"),
            "customer_account_id": account_id,
            "created_by_user_id": actor.user_id,
            "conversation_id": conversation_id,
            "asset_id": new.asset_id,
            "description": description,
            "symptoms": symptoms or None,
            "severity": new.severity,
            "priority": Priority.NORMAL,
            "related_complaint_id": new.follow_up_of_complaint_id,
            "relation_kind": None
            if new.follow_up_of_complaint_id is None
            else RelationKind.FOLLOW_UP,
        },
        operation=Operation.CREATE_COMPLAINT,
        party=Party.CUSTOMER,
    )
    review = open_review(
        uow,
        complaint.id,
        ApprovalType.COMPLAINT_REVIEW,
        operation=Operation.CREATE_COMPLAINT,
        party=Party.CUSTOMER,
        kind=ReviewKind.INITIAL,
    )
    uow.audit.record(
        action="complaint.created",
        resource_type="complaint",
        resource_id=complaint.id,
        changes={
            "reference": complaint.reference,
            "asset_id": new.asset_id,
            "severity": new.severity,
            "confirm_not_duplicate": new.confirm_not_duplicate,
            "different_from": sorted(map(str, new.different_from)),
            "follow_up_of": new.follow_up_of_complaint_id,
        },
    )
    uow.outbox.add(
        event_type="ComplaintCreated",
        aggregate_type="complaint",
        aggregate_id=complaint.id,
        payload={"complaint_id": str(complaint.id), "review_id": str(review.id)},
    )
    uow.limits.take(Limited.COMPLAINTS, actor.user_id)
    return complaint


def _account(uow: UnitOfWork, actor: ActorContext, new: NewComplaint) -> UUID:
    if new.asset_id is not None:
        asset = own_asset(uow, actor, new.asset_id)
        if new.customer_account_id not in (None, asset.customer_account_id):
            raise InvalidInputError(
                "The asset belongs to another account.",
                details={"field": "customer_account_id"},
            )
        return asset.customer_account_id
    if new.customer_account_id is not None:
        if new.customer_account_id not in actor.account_ids:
            raise NotFoundError()
        return new.customer_account_id
    if len(actor.account_ids) != 1:
        raise InvalidInputError(
            "Choose the customer account or the asset.",
            details={"field": "customer_account_id"},
        )
    return next(iter(actor.account_ids))


def _refuse_duplicate(uow: UnitOfWork, account_id: UUID, asset_id: UUID, new: NewComplaint) -> None:
    candidates = [
        candidate
        for candidate in find_similar(uow, account_id, asset_id, now=datetime.now(UTC))
        # The customer has named these already.
        if candidate.complaint_id not in (new.follow_up_of_complaint_id, *new.different_from)
    ]
    if candidates:
        raise PossibleDuplicateError(
            details={
                "candidates": [
                    {
                        "complaint_id": str(candidate.complaint_id),
                        "display_reference": candidate.reference,
                        "status": candidate.status,
                        "created_at": candidate.created_at.isoformat(),
                        "description": candidate.description,
                        "match_reason": candidate.match_reason,
                        "allowed_actions": list(candidate.allowed_actions),
                    }
                    for candidate in candidates
                ]
            }
        )


class CreateComplaint:
    """One transaction: the complaint, its history, its review, the audit and outbox events.

    Nothing is created when a similar complaint exists and the customer has not said that this
    is another problem.
    """

    required_permission: ClassVar[Permission] = Permission.COMPLAINT_CREATE
    _operation = "complaint.create"

    def __init__(self, open_unit_of_work: UnitOfWorkFactory) -> None:
        self._open_unit_of_work = open_unit_of_work

    def execute(
        self, actor: ActorContext, new: NewComplaint, *, idempotency_key: str
    ) -> CreatedComplaint:
        actor.require(self.required_permission)
        description = check_description(new.description)
        symptoms = check_symptoms(new.symptoms)
        request = {
            "description": description,
            "asset_id": new.asset_id,
            "customer_account_id": new.customer_account_id,
            "symptoms": symptoms,
            "severity": new.severity,
            "confirm_not_duplicate": new.confirm_not_duplicate,
            "follow_up_of_complaint_id": new.follow_up_of_complaint_id,
        }
        with self._open_unit_of_work(actor) as uow:
            earlier = uow.idempotency.begin(
                operation=self._operation, key=idempotency_key, request=request
            )
            if earlier is not None and earlier.resource_id is not None:
                return CreatedComplaint(
                    complaint_id=earlier.resource_id,
                    reference=str(earlier.result["reference"]),
                    status=ComplaintStatus(str(earlier.result["status"])),
                    created_at=datetime.fromisoformat(str(earlier.result["created_at"])),
                )

            complaint = report_problem(uow, actor, new)
            uow.idempotency.complete(
                operation=self._operation,
                key=idempotency_key,
                resource_id=complaint.id,
                result={
                    "reference": complaint.reference,
                    "status": complaint.status,
                    "created_at": complaint.created_at.isoformat(),
                },
            )
            uow.commit()
            return _created(complaint)


def _created(complaint: ComplaintRecord) -> CreatedComplaint:
    return CreatedComplaint(
        complaint_id=complaint.id,
        reference=complaint.reference,
        status=complaint.status,
        created_at=complaint.created_at,
    )
