"""From a reported problem to an admin's decision (Doc 12, Phase 3, Part B)."""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from functools import partial
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.application.complaints.create import (
    CheckSimilarComplaints,
    CreateComplaint,
    CreatedComplaint,
    NewComplaint,
)
from app.application.complaints.read import GetComplaint, GetComplaintTimeline, ListComplaints
from app.application.complaints.update import ComplaintCorrection, UpdateComplaint
from app.application.context import ActorContext
from app.application.information_requests.answer import (
    CancelInformationRequest,
    GetInformationRequest,
    ListInformationRequests,
    SubmitInformationResponse,
)
from app.application.reviews.complaint_decisions import (
    ApproveComplaint,
    RejectComplaint,
    RequestComplaintChanges,
)
from app.application.reviews.decisions import DecisionInput, DecisionResult
from app.application.reviews.read import GetReview, ListPendingReviews
from app.common.exceptions import (
    AppError,
    ComplaintStateError,
    IdempotencyKeyReusedError,
    InformationRequestNotOpenError,
    InvalidInputError,
    MissingFieldsError,
    NotFoundError,
    PermissionDeniedError,
    PossibleDuplicateError,
    ReviewNotPendingError,
    StaleVersionError,
)
from app.domain.approvals.enums import ApprovalStatus, ApprovalType, ReviewKind
from app.domain.assets.enums import AssetStatus
from app.domain.complaints.enums import (
    ClosedBy,
    ComplaintStatus,
    Priority,
    RelationKind,
    Severity,
)
from app.domain.complaints.rules import ComplaintAction, MatchReason
from app.domain.information_requests.enums import InformationRequestStatus
from app.domain.organizations.enums import CustomerAccountStatus, Role
from app.infrastructure.database.models import (
    ApprovalDecision,
    ApprovalRequest,
    Asset,
    AuditEvent,
    Complaint,
    ComplaintStatusHistory,
    CustomerAccount,
    IdempotencyRecord,
    InformationRequest,
    InformationResponse,
    Notification,
    OutboxEvent,
    WorkOrder,
)
from app.infrastructure.database.unit_of_work import unit_of_work_factory
from app.infrastructure.outbox.writer import SqlOutbox
from tests.integration.signin import call, error_code
from tests.integration.world import World, typed_reason

pytestmark = pytest.mark.integration
Factory = sessionmaker[Session]

TABLES = (
    Complaint,
    ComplaintStatusHistory,
    ApprovalRequest,
    ApprovalDecision,
    InformationRequest,
    InformationResponse,
    AuditEvent,
    OutboxEvent,
    IdempotencyRecord,
    Notification,
)


def key() -> str:
    return f"key-{uuid4().hex}"


@dataclass
class Intake:
    """One organization, with a second asset that has no complaint yet."""

    world: World
    session_factory: Factory
    asset_id: UUID

    def __post_init__(self) -> None:
        self.uow = unit_of_work_factory(self.session_factory)
        self.customer = self.world.person(Role.CUSTOMER)
        self.admin = self.world.person(Role.ADMIN)
        self.technician = self.world.person(Role.TECHNICIAN)

    def create(self, **values: Any) -> CreatedComplaint:
        values = {"description": "It leaks.", "asset_id": self.asset_id, **values}
        return CreateComplaint(self.uow).execute(
            values.pop("actor", self.customer),
            NewComplaint(**{k: v for k, v in values.items() if k != "key"}),
            idempotency_key=values.get("key", key()),
        )

    def review(self, complaint_id: UUID) -> ApprovalRequest:
        """The newest complaint review."""
        with self.session_factory() as session:
            return session.scalars(
                select(ApprovalRequest)
                .where(
                    ApprovalRequest.complaint_id == complaint_id,
                    ApprovalRequest.approval_type == ApprovalType.COMPLAINT_REVIEW,
                )
                .order_by(ApprovalRequest.version.desc())
                .limit(1)
            ).one()

    def decide(
        self, use_case: Any, complaint_id: UUID, comment: str | None = "Because.", **options: Any
    ) -> DecisionResult:
        review = self.review(complaint_id)
        result: DecisionResult = use_case(self.uow).execute(
            options.get("actor", self.admin),
            DecisionInput(
                review_id=review.id,
                expected_version=options.get("version", review.version),
                comment=comment,
            ),
            idempotency_key=options.get("key", key()),
        )
        return result

    def question(self, complaint_id: UUID) -> InformationRequest:
        with self.session_factory() as session:
            return session.scalars(
                select(InformationRequest)
                .where(InformationRequest.complaint_id == complaint_id)
                .order_by(InformationRequest.created_at.desc())
                .limit(1)
            ).one()

    def asked(self) -> tuple[UUID, UUID]:
        """A complaint for which the admin asked a question: (complaint, request)."""
        complaint_id = self.create().complaint_id
        self.decide(RequestComplaintChanges, complaint_id, "Which room?")
        return complaint_id, self.question(complaint_id).id

    def answer(self, request_id: UUID, **options: Any) -> Any:
        return SubmitInformationResponse(self.uow).execute(
            options.get("actor", self.customer),
            request_id,
            options.get("answers", {"details": "Room 204."}),
            idempotency_key=options.get("key", key()),
        )

    def row(self, complaint_id: UUID) -> Complaint:
        with self.session_factory() as session:
            return session.get_one(Complaint, complaint_id)

    def set(self, complaint_id: UUID, **values: Any) -> None:
        with self.session_factory.begin() as session:
            row = session.get_one(Complaint, complaint_id)
            for field, value in values.items():
                setattr(row, field, value)

    def counts(self) -> dict[str, int]:
        with self.session_factory() as session:
            return {
                table.__name__: session.scalar(
                    select(func.count())
                    .select_from(table)
                    .where(table.organization_id == self.world.organization_id)
                )
                or 0
                for table in TABLES
            }

    def events(self, complaint_id: UUID) -> list[str]:
        with self.session_factory() as session:
            rows = session.scalars(
                select(OutboxEvent)
                .where(OutboxEvent.payload["complaint_id"].astext == str(complaint_id))
                .order_by(OutboxEvent.created_at)
            )
            return [row.event_type for row in rows]

    def audit(self, resource_id: UUID) -> list[AuditEvent]:
        with self.session_factory() as session:
            return list(
                session.scalars(
                    select(AuditEvent)
                    .where(AuditEvent.resource_id == resource_id)
                    .order_by(AuditEvent.created_at)
                )
            )

    def history(self, complaint_id: UUID) -> list[tuple[ComplaintStatus | None, ComplaintStatus]]:
        with self.session_factory() as session:
            rows = session.scalars(
                select(ComplaintStatusHistory)
                .where(ComplaintStatusHistory.complaint_id == complaint_id)
                .order_by(ComplaintStatusHistory.created_at)
            )
            return [(row.previous_status, row.new_status) for row in rows]


def _new_asset(session_factory: Factory, world: World) -> UUID:
    with session_factory.begin() as session:
        known = session.get_one(Asset, world.ids[Asset])
        asset = Asset(
            organization_id=world.organization_id,
            customer_account_id=known.customer_account_id,
            asset_type_id=known.asset_type_id,
            service_region_id=known.service_region_id,
            external_ref=f"A-{uuid4().hex[:8]}",
        )
        session.add(asset)
        session.flush()
        return asset.id


def make_intake(session_factory: Factory, world: World) -> Intake:
    return Intake(world, session_factory, _new_asset(session_factory, world))


@pytest.fixture
def intake(session_factory: Factory, org_a: World) -> Intake:
    return make_intake(session_factory, org_a)


def together(*calls: Callable[[], Any]) -> list[Any]:
    """Runs all at the same time. An ``AppError`` is a result like any other."""

    def run(one: Callable[[], Any]) -> Any:
        try:
            return one()
        except AppError as error:
            return error

    with ThreadPoolExecutor(len(calls)) as pool:
        return list(pool.map(run, calls))


# --- Creating -----------------------------------------------------------------------------


def test_a_new_complaint_is_saved_with_everything_that_belongs_to_it(intake: Intake) -> None:
    created = intake.create(
        description="  It leaks.  ", severity=Severity.SAFETY_RISK, symptoms={"error_code": "E42"}
    )

    complaint = intake.row(created.complaint_id)
    assert (created.reference, created.status) == ("FO-2", ComplaintStatus.PENDING_ADMIN_REVIEW)
    assert (complaint.description, complaint.symptoms) == ("It leaks.", {"error_code": "E42"})
    assert complaint.created_by_user_id == intake.world.customer_id
    # A safety risk does not raise the priority. The admin decides.
    assert (complaint.severity, complaint.priority) == (Severity.SAFETY_RISK, Priority.NORMAL)
    review = intake.review(complaint.id)
    assert (review.status, review.kind, review.version) == (
        ApprovalStatus.PENDING,
        ReviewKind.INITIAL,
        1,
    )
    assert intake.history(complaint.id) == [(None, ComplaintStatus.PENDING_ADMIN_REVIEW)]
    assert intake.events(complaint.id) == ["ApprovalRequested", "ComplaintCreated"]
    (audit,) = intake.audit(complaint.id)
    assert (audit.action, audit.actor_id) == ("complaint.created", intake.world.customer_id)
    assert "leaks" not in str(audit.changes)


def test_the_same_request_twice_creates_one_complaint(intake: Intake) -> None:
    same = key()

    first, second = intake.create(key=same), intake.create(key=same)

    assert first == second
    with pytest.raises(IdempotencyKeyReusedError):
        intake.create(key=same, description="Something else.")


def test_the_same_request_at_the_same_time_creates_one_complaint(intake: Intake) -> None:
    same, before = key(), intake.counts()

    results = together(*[lambda: intake.create(key=same)] * 4)

    assert len(set(results)) == 1
    assert intake.counts()["Complaint"] == before["Complaint"] + 1


def test_references_are_never_used_twice(intake: Intake) -> None:
    results = together(*[lambda: intake.create(confirm_not_duplicate=True)] * 6)

    assert sorted(result.reference for result in results) == [f"FO-{n}" for n in range(2, 8)]


def test_each_organization_counts_for_itself(
    intake: Intake, session_factory: Factory, org_b: World
) -> None:
    assert intake.create().reference == "FO-2"
    assert make_intake(session_factory, org_b).create().reference == "FO-2"


@pytest.mark.parametrize(
    "values",
    [
        {"description": "   "},
        {"description": "x" * 4001},
        {"symptoms": {"nested": {"no": "thanks"}}},
        {"symptoms": {"long": "x" * 501}},
        {"symptoms": {str(n): n for n in range(21)}},
    ],
)
def test_unusable_input_is_refused(intake: Intake, values: dict[str, Any]) -> None:
    with pytest.raises(InvalidInputError):
        intake.create(**values)


def test_assets_and_accounts_of_others_do_not_exist(
    intake: Intake, org_b: World, session_factory: Factory
) -> None:
    other_customer = replace(intake.customer, account_ids=frozenset({uuid4()}))
    before = intake.counts()

    with pytest.raises(NotFoundError):
        intake.create(asset_id=org_b.ids[Asset])
    with pytest.raises(NotFoundError):
        intake.create(actor=other_customer)
    with pytest.raises(NotFoundError):
        intake.create(asset_id=None, customer_account_id=org_b.ids[CustomerAccount])
    with pytest.raises(NotFoundError):
        CheckSimilarComplaints(intake.uow).execute(other_customer, intake.asset_id)

    assert intake.counts() == before


def test_a_retired_asset_and_an_inactive_account_are_refused(intake: Intake) -> None:
    with intake.session_factory.begin() as session:
        session.get_one(Asset, intake.asset_id).status = AssetStatus.RETIRED
    with pytest.raises(InvalidInputError):
        intake.create()
    with intake.session_factory.begin() as session:
        account = session.get_one(CustomerAccount, intake.world.ids[CustomerAccount])
        account.status = CustomerAccountStatus.INACTIVE
    with pytest.raises(InvalidInputError):
        intake.create(asset_id=None)


def test_without_an_asset_the_account_must_be_clear(intake: Intake) -> None:
    account_id = intake.world.ids[CustomerAccount]
    several = replace(intake.customer, account_ids=frozenset({account_id, uuid4()}))

    only_one = intake.create(asset_id=None)
    chosen = intake.create(asset_id=None, actor=several, customer_account_id=account_id)
    with pytest.raises(InvalidInputError):
        intake.create(asset_id=None, actor=several)

    for created in (only_one, chosen):
        assert intake.row(created.complaint_id).customer_account_id == account_id


# --- Possible duplicates ------------------------------------------------------------------


def test_a_possible_duplicate_stops_creation_until_it_is_confirmed(intake: Intake) -> None:
    first = intake.create()
    before = intake.counts()

    with pytest.raises(PossibleDuplicateError) as error:
        intake.create(description="Still leaking.")

    assert intake.counts() == before
    candidates: Any = error.value.details["candidates"]
    (candidate,) = candidates
    assert candidate["display_reference"] == first.reference
    assert candidate["match_reason"] == MatchReason.OPEN
    assert candidate["allowed_actions"] == [ComplaintAction.ADD_NOTE]
    confirmed = intake.create(description="Another problem.", confirm_not_duplicate=True)
    assert confirmed.reference != first.reference


@pytest.mark.parametrize(
    ("status", "days_ago", "expected"),
    [
        (ComplaintStatus.ASSIGNED, None, MatchReason.OPEN),
        (
            ComplaintStatus.AWAITING_CUSTOMER_CONFIRMATION,
            None,
            MatchReason.AWAITING_CONFIRMATION,
        ),
        (ComplaintStatus.COMPLETED, 13, MatchReason.RECENTLY_COMPLETED),
        (ComplaintStatus.COMPLETED, 15, None),
        (ComplaintStatus.REJECTED, None, None),
        (ComplaintStatus.CANCELLED, None, None),
    ],
)
def test_which_complaints_count_as_possible_duplicates(
    intake: Intake, status: ComplaintStatus, days_ago: int | None, expected: MatchReason | None
) -> None:
    values: dict[str, Any] = {"status": status}
    if days_ago is not None:
        values |= {
            "completed_at": datetime.now(UTC) - timedelta(days=days_ago),
            "closed_by": ClosedBy.CUSTOMER,
        }
    intake.set(intake.create().complaint_id, **values)

    similar = CheckSimilarComplaints(intake.uow).execute(intake.customer, intake.asset_id)

    assert [found.match_reason for found in similar] == ([] if expected is None else [expected])
    if expected is MatchReason.RECENTLY_COMPLETED:
        assert similar[0].allowed_actions == [ComplaintAction.REOPEN]
    if expected is None:
        intake.create()


def test_without_an_asset_nothing_is_compared(intake: Intake) -> None:
    intake.create(asset_id=None)
    intake.create(asset_id=None)

    assert CheckSimilarComplaints(intake.uow).execute(intake.customer, None) == []


def test_two_reports_at_the_same_time_create_one_complaint(intake: Intake) -> None:
    results = together(intake.create, intake.create)

    assert sorted(type(result).__name__ for result in results) == [
        "CreatedComplaint",
        "PossibleDuplicateError",
    ]


def test_a_follow_up_needs_a_completed_complaint_of_the_same_account(intake: Intake) -> None:
    first = intake.create()

    with pytest.raises(ComplaintStateError):
        intake.create(confirm_not_duplicate=True, follow_up_of_complaint_id=first.complaint_id)
    with pytest.raises(NotFoundError):
        intake.create(confirm_not_duplicate=True, follow_up_of_complaint_id=uuid4())

    intake.set(
        first.complaint_id,
        status=ComplaintStatus.COMPLETED,
        completed_at=datetime.now(UTC) - timedelta(days=30),
        closed_by=ClosedBy.CUSTOMER,
    )
    second = intake.create(follow_up_of_complaint_id=first.complaint_id)

    assert intake.row(second.complaint_id).relation_kind is RelationKind.FOLLOW_UP
    details = GetComplaint(intake.uow).execute(intake.customer, first.complaint_id)
    assert [link.reference for link in details.view.follow_ups] == [second.reference]
    assert details.allowed_actions == [ComplaintAction.REPORT_AGAIN]  # Too late to reopen.


# --- Decisions ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("use_case", "status", "event", "action"),
    [
        (ApproveComplaint, "approved", "ComplaintApproved", "complaint.approved"),
        (RejectComplaint, "rejected", "ComplaintRejected", "complaint.rejected"),
        (
            RequestComplaintChanges,
            "awaiting_customer_info",
            "InformationRequested",
            "complaint.changes_requested",
        ),
    ],
)
def test_a_decision_is_saved_with_everything_that_belongs_to_it(
    intake: Intake, use_case: Any, status: str, event: str, action: str
) -> None:
    complaint_id = intake.create().complaint_id

    result = intake.decide(use_case, complaint_id)

    assert intake.row(complaint_id).status == result.complaint_status == status
    assert intake.review(complaint_id).status.value == result.outcome.value
    assert intake.history(complaint_id)[-1] == (ComplaintStatus.PENDING_ADMIN_REVIEW, status)
    assert intake.events(complaint_id)[-1] == event
    audit = intake.audit(complaint_id)[-1]
    assert (audit.action, typed_reason(intake.session_factory, audit), audit.actor_id) == (
        action,
        "Because.",
        intake.world.admin_id,
    )


def test_a_rejection_and_a_question_need_a_comment(intake: Intake) -> None:
    complaint_id = intake.create().complaint_id

    for use_case in (RejectComplaint, RequestComplaintChanges):
        with pytest.raises(InvalidInputError):
            intake.decide(use_case, complaint_id, comment=" ")
    intake.decide(ApproveComplaint, complaint_id, comment=None)


def test_the_same_decision_twice_is_one_decision(intake: Intake) -> None:
    complaint_id, same = intake.create().complaint_id, key()

    first = intake.decide(ApproveComplaint, complaint_id, key=same)
    events = intake.events(complaint_id)

    assert intake.decide(ApproveComplaint, complaint_id, key=same) == first
    assert intake.events(complaint_id) == events
    with pytest.raises(IdempotencyKeyReusedError):
        intake.decide(RejectComplaint, complaint_id, key=same)


def test_a_decided_review_and_an_old_version_are_refused(intake: Intake) -> None:
    complaint_id = intake.create().complaint_id

    with pytest.raises(StaleVersionError):
        intake.decide(ApproveComplaint, complaint_id, version=2)
    intake.decide(ApproveComplaint, complaint_id)
    with pytest.raises(ReviewNotPendingError):
        intake.decide(RejectComplaint, complaint_id)

    assert intake.row(complaint_id).status is ComplaintStatus.APPROVED


def test_of_two_admins_exactly_one_decides(intake: Intake) -> None:
    for _ in range(5):
        complaint_id = intake.create(confirm_not_duplicate=True).complaint_id

        results = together(
            partial(intake.decide, ApproveComplaint, complaint_id),
            partial(intake.decide, RejectComplaint, complaint_id),
        )

        assert sorted(type(result).__name__ for result in results) == [
            "DecisionResult",
            "ReviewNotPendingError",
        ]
        with intake.session_factory() as session:
            decisions = session.scalars(
                select(ApprovalDecision).where(
                    ApprovalDecision.approval_request_id == intake.review(complaint_id).id
                )
            ).all()
        assert len(decisions) == 1


def test_an_admin_who_decides_about_their_own_complaint_is_visible_in_the_audit(
    intake: Intake,
) -> None:
    both = replace(
        intake.admin,
        user_id=intake.world.customer_id,
        account_ids=intake.customer.account_ids,
    )
    own, other = intake.create(), intake.create(confirm_not_duplicate=True)

    intake.decide(ApproveComplaint, own.complaint_id, actor=both)
    intake.decide(ApproveComplaint, other.complaint_id)

    flags = [
        (intake.audit(c.complaint_id)[-1].changes or {})["own_complaint"] for c in (own, other)
    ]
    assert flags == [True, False]


@pytest.mark.parametrize("completed_before", [True, False])
def test_a_rejected_reopen_goes_back_to_completed(intake: Intake, completed_before: bool) -> None:
    complaint_id = intake.create().complaint_id
    earlier = datetime.now(UTC) - timedelta(days=3)
    if completed_before:
        intake.set(complaint_id, completed_at=earlier, closed_by=ClosedBy.SYSTEM_TIMEOUT)
    with intake.session_factory.begin() as session:
        session.get_one(ApprovalRequest, intake.review(complaint_id).id).kind = ReviewKind.REOPEN

    result = intake.decide(RejectComplaint, complaint_id)

    complaint = intake.row(complaint_id)
    assert result.complaint_status is complaint.status is ComplaintStatus.COMPLETED
    actions = GetComplaint(intake.uow).execute(intake.customer, complaint_id).allowed_actions
    if completed_before:
        # The earlier outcome stands, and the time to reopen does not start again.
        assert (complaint.completed_at, complaint.closed_by) == (earlier, ClosedBy.SYSTEM_TIMEOUT)
        assert actions == [ComplaintAction.REOPEN]
    else:
        assert complaint.completed_at is not None
        assert complaint.closed_by is ClosedBy.ADMIN
        assert actions == [ComplaintAction.REPORT_AGAIN]


# --- Questions and answers ----------------------------------------------------------------


def test_a_question_is_answered_and_the_review_comes_back(intake: Intake) -> None:
    complaint_id, request_id = intake.asked()
    assert GetInformationRequest(intake.uow).execute(intake.customer, request_id).prompt == (
        "Which room?"
    )

    result = intake.answer(request_id)

    assert result.complaint_status is ComplaintStatus.PENDING_ADMIN_REVIEW
    review = intake.review(complaint_id)
    assert (review.version, review.status, review.kind) == (
        2,
        ApprovalStatus.PENDING,
        ReviewKind.INITIAL,
    )
    details = GetReview(intake.uow).execute(intake.admin, review.id)
    assert [(a.prompt, a.answers) for a in details.answers] == [
        ("Which room?", {"details": "Room 204."})
    ]
    # One transaction saves both, with the same time, so their order is not defined.
    assert sorted(intake.events(complaint_id)[-2:]) == [
        "ApprovalRequested",
        "InformationRequestAnswered",
    ]
    (audit,) = intake.audit(request_id)
    assert audit.action == "information_request.answered"
    assert "204" not in str(audit.changes)
    # The loop can go on.
    intake.decide(RequestComplaintChanges, complaint_id, "And which floor?")
    intake.answer(intake.question(complaint_id).id)
    assert intake.review(complaint_id).version == 3


def test_a_reopen_review_stays_one_after_a_question(intake: Intake) -> None:
    complaint_id = intake.create().complaint_id
    with intake.session_factory.begin() as session:
        review = session.get_one(ApprovalRequest, intake.review(complaint_id).id)
        review.kind, review.reason = ReviewKind.REOPEN, "It leaks again."

    intake.decide(RequestComplaintChanges, complaint_id)
    intake.answer(intake.question(complaint_id).id)

    again = intake.review(complaint_id)
    assert (again.kind, again.reason) == (ReviewKind.REOPEN, "It leaks again.")


def test_an_incomplete_answer_changes_nothing(intake: Intake) -> None:
    _, request_id = intake.asked()
    before = intake.counts()

    with pytest.raises(MissingFieldsError) as error:
        intake.answer(request_id, answers={"details": "  "})
    with pytest.raises(InvalidInputError):
        intake.answer(request_id, answers={"details": "Room 204.", "status": "approved"})

    assert error.value.details == {"missing_fields": ["details"]}
    assert intake.counts() == before


def test_a_question_is_answered_once(intake: Intake) -> None:
    complaint_id, request_id = intake.asked()
    same = key()

    results = together(*[lambda: intake.answer(request_id, key=same)] * 3)

    assert len(set(results)) == 1
    with pytest.raises(InformationRequestNotOpenError):
        intake.answer(request_id)
    assert intake.review(complaint_id).version == 2


def test_any_member_of_the_account_may_answer_and_nobody_else(intake: Intake, org_b: World) -> None:
    _, request_id = intake.asked()
    colleague = replace(intake.customer, user_id=intake.world.technician_user_id)
    other_customer = replace(intake.customer, account_ids=frozenset({uuid4()}))
    admin = replace(
        intake.admin, permissions=intake.admin.permissions | intake.customer.permissions
    )

    with pytest.raises(PermissionDeniedError):
        intake.answer(request_id, actor=admin)  # Sees it, but cannot speak for the customer.
    for stranger in (other_customer, intake.technician, org_b.person(Role.CUSTOMER)):
        with pytest.raises(NotFoundError):
            intake.answer(request_id, actor=stranger)
        assert not any(
            row.id == request_id
            for row in ListInformationRequests(intake.uow).execute(stranger, limit=100)
        )

    assert intake.answer(request_id, actor=colleague).status is InformationRequestStatus.ANSWERED


def test_an_admin_can_cancel_a_question(intake: Intake) -> None:
    complaint_id, request_id = intake.asked()
    same = key()

    for _ in range(2):  # The second one is a repetition.
        cancelled = CancelInformationRequest(intake.uow).execute(
            intake.admin, request_id, reason="Found it.", idempotency_key=same
        )
        assert cancelled.status is InformationRequestStatus.CANCELLED

    assert intake.row(complaint_id).status is ComplaintStatus.PENDING_ADMIN_REVIEW
    assert intake.review(complaint_id).version == 2
    (entry,) = intake.audit(request_id)
    assert typed_reason(intake.session_factory, entry) == "Found it."
    with pytest.raises(InformationRequestNotOpenError):
        intake.answer(request_id)


def test_answer_and_cancel_at_the_same_time_have_one_winner(intake: Intake) -> None:
    for _ in range(5):
        complaint_id = intake.create(confirm_not_duplicate=True).complaint_id
        intake.decide(RequestComplaintChanges, complaint_id)
        request_id = intake.question(complaint_id).id

        results = together(
            partial(intake.answer, request_id),
            partial(
                CancelInformationRequest(intake.uow).execute,
                intake.admin,
                request_id,
                reason="Found it.",
                idempotency_key=key(),
            ),
        )

        assert sum(isinstance(r, InformationRequestNotOpenError) for r in results) == 1
        assert intake.review(complaint_id).version == 2


# --- All or nothing -----------------------------------------------------------------------


@pytest.mark.parametrize(
    "step", ["create", "approve", "reject", "ask", "answer", "cancel_question"]
)
def test_a_failure_in_the_middle_leaves_nothing_behind(
    intake: Intake, step: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    complaint_id, request_id = intake.asked()
    open_review = intake.create(confirm_not_duplicate=True).complaint_id
    steps: dict[str, Callable[[], Any]] = {
        "create": lambda: intake.create(confirm_not_duplicate=True),
        "approve": lambda: intake.decide(ApproveComplaint, open_review),
        "reject": lambda: intake.decide(RejectComplaint, open_review),
        "ask": lambda: intake.decide(RequestComplaintChanges, open_review),
        "answer": lambda: intake.answer(request_id),
        "cancel_question": lambda: CancelInformationRequest(intake.uow).execute(
            intake.admin, request_id, reason="Found it.", idempotency_key=key()
        ),
    }
    before = intake.counts()
    statuses = [intake.row(c).status for c in (complaint_id, open_review)]
    saved = SqlOutbox.add

    def save_and_fail(self: SqlOutbox, **values: Any) -> UUID:
        saved(self, **values)
        self._session.flush()
        raise RuntimeError("the power went out")

    monkeypatch.setattr(SqlOutbox, "add", save_and_fail)
    with pytest.raises(RuntimeError, match="power"):
        steps[step]()

    assert intake.counts() == before
    assert [intake.row(c).status for c in (complaint_id, open_review)] == statuses


# --- Corrections by an admin --------------------------------------------------------------


def _correct(intake: Intake, complaint_id: UUID, **values: Any) -> Any:
    values.setdefault("expected_version", intake.row(complaint_id).version)
    return UpdateComplaint(intake.uow).execute(
        values.pop("actor", intake.admin), complaint_id, ComplaintCorrection(**values)
    )


def test_an_admin_corrects_severity_and_priority_separately(intake: Intake) -> None:
    complaint_id = intake.create(severity=Severity.MINOR).complaint_id

    corrected = _correct(intake, complaint_id, severity=Severity.SAFETY_RISK)
    assert (corrected.severity, corrected.priority) == (Severity.SAFETY_RISK, Priority.NORMAL)
    raised = _correct(intake, complaint_id, priority=Priority.URGENT)
    assert (raised.severity, raised.priority) == (Severity.SAFETY_RISK, Priority.URGENT)
    same = _correct(intake, complaint_id, priority=Priority.URGENT)

    assert same.version == raised.version
    assert [event.changes for event in intake.audit(complaint_id)[1:]] == [
        {"severity": {"old": "minor", "new": "safety_risk"}},
        {"priority": {"old": "normal", "new": "urgent"}},
    ]
    with pytest.raises(StaleVersionError):
        _correct(intake, complaint_id, expected_version=1, priority=Priority.LOW)


def test_the_asset_changes_only_before_a_work_order(intake: Intake, org_b: World) -> None:
    complaint_id = intake.create().complaint_id
    world_asset = intake.world.ids[Asset]

    with pytest.raises(InvalidInputError):
        _correct(intake, complaint_id, asset_id=org_b.ids[Asset])
    assert _correct(intake, complaint_id, asset_id=world_asset).asset_id == world_asset
    with intake.session_factory.begin() as session:
        session.add(
            WorkOrder(
                organization_id=intake.world.organization_id,
                complaint_id=complaint_id,
                reference="WO-77",
            )
        )
    with pytest.raises(ComplaintStateError):
        _correct(intake, complaint_id, asset_id=intake.asset_id)


def test_a_finished_complaint_is_not_corrected(intake: Intake) -> None:
    complaint_id = intake.create().complaint_id
    intake.decide(RejectComplaint, complaint_id)

    with pytest.raises(ComplaintStateError):
        _correct(intake, complaint_id, priority=Priority.LOW)


# --- Reading ------------------------------------------------------------------------------


def test_pending_reviews_show_safety_risks_first_then_the_oldest(intake: Intake) -> None:
    created = [
        intake.create(confirm_not_duplicate=True, severity=severity).reference
        for severity in (None, Severity.SAFETY_RISK, Severity.MINOR, Severity.SAFETY_RISK)
    ]
    expected = [created[1], created[3], created[0], created[2]]
    use_case = ListPendingReviews(intake.uow)

    everything = use_case.execute(intake.admin, limit=10)
    pages, after = [], None
    for _ in range(4):
        (row,) = use_case.execute(
            intake.admin, approval_type=ApprovalType.COMPLAINT_REVIEW, after_id=after, limit=1
        )
        pages.append(row.complaint_reference)
        after = row.review.id

    assert [row.complaint_reference for row in everything] == expected == pages
    assert not use_case.execute(intake.admin, after_id=after, limit=1)
    assert not use_case.execute(intake.admin, approval_type=ApprovalType.REPORT_REVIEW, limit=10)


def test_complaints_are_listed_newest_first_and_page_by_page(intake: Intake) -> None:
    for _ in range(3):
        intake.create(confirm_not_duplicate=True)
    use_case = ListComplaints(intake.uow)

    references, after = [], None
    while page := use_case.execute(intake.customer, after_id=after, limit=2):
        references += [row.reference for row in page]
        after = page[-1].id

    assert references == ["FO-4", "FO-3", "FO-2", "FO-1"]
    assert not use_case.execute(intake.customer, status=ComplaintStatus.APPROVED, limit=5)


def test_a_customer_sees_the_reason_but_not_the_priority_or_the_admins_name(
    intake: Intake,
) -> None:
    complaint_id = intake.create().complaint_id
    _correct(intake, complaint_id, priority=Priority.LOW)
    intake.decide(RejectComplaint, complaint_id, "Not our machine.")

    def read(actor: ActorContext) -> tuple[Any, list[Any]]:
        details = GetComplaint(intake.uow).execute(actor, complaint_id)
        timeline = GetComplaintTimeline(intake.uow).execute(actor, complaint_id, limit=10)
        return details.view.complaint.priority, [(e.reason, e.actor_name) for e in timeline]

    assert read(intake.customer) == (None, [(None, "Customer"), ("Not our machine.", None)])
    assert read(intake.admin) == (
        Priority.LOW,
        [(None, "Customer"), ("Not our machine.", "Admin")],
    )


def test_nobody_reads_what_is_not_theirs(intake: Intake, org_b: World) -> None:
    complaint_id, request_id = intake.asked()
    review_id = intake.review(complaint_id).id
    strangers = (
        replace(intake.customer, account_ids=frozenset()),
        intake.technician,  # No assignment for this complaint.
        org_b.person(Role.ADMIN),
        org_b.person(Role.CUSTOMER),
    )

    for actor in strangers:
        for read in (
            lambda a=actor: GetComplaint(intake.uow).execute(a, complaint_id),
            lambda a=actor: GetComplaintTimeline(intake.uow).execute(a, complaint_id, limit=5),
            lambda a=actor: GetInformationRequest(intake.uow).execute(a, request_id),
        ):
            with pytest.raises(NotFoundError):
                read()
        listed = ListComplaints(intake.uow).execute(actor, limit=100)
        assert complaint_id not in {row.id for row in listed}
    foreign_admin = org_b.person(Role.ADMIN)
    with pytest.raises(NotFoundError):
        GetReview(intake.uow).execute(foreign_admin, review_id)
    with pytest.raises(NotFoundError):
        intake.decide(ApproveComplaint, complaint_id, actor=foreign_admin)
    with pytest.raises(NotFoundError):
        _correct(intake, complaint_id, actor=foreign_admin, priority=Priority.LOW)


# --- HTTP ---------------------------------------------------------------------------------


@dataclass
class Http:
    app: FastAPI
    world: World

    def __call__(
        self, role: Role, path: str, json: dict[str, Any] | None = None, **options: Any
    ) -> Any:
        method = options.get("method", "GET" if json is None else "POST")
        headers = {} if method != "POST" else {"Idempotency-Key": options.get("key", key())}
        return call(
            self.app,
            self.world.clerk[role],
            f"/api/v1{path}",
            method=method,
            json=json,
            headers=options.get("headers", headers),
        )


@pytest.fixture
def http(signed_in_app: FastAPI, org_a: World) -> Http:
    return Http(signed_in_app, org_a)


def test_the_whole_intake_over_http(http: Http, intake: Intake) -> None:
    body = {"asset_id": str(intake.asset_id), "description": "It leaks.", "severity": "minor"}
    created = http(Role.CUSTOMER, "/complaints", body)
    assert created.status_code == 201
    assert created.json()["display_reference"] == "FO-2"
    complaint = f"/complaints/{created.json()['complaint_id']}"

    duplicate = http(Role.CUSTOMER, "/complaints", body)
    assert error_code(duplicate) == (409, "POSSIBLE_DUPLICATE")
    assert duplicate.json()["error"]["details"]["candidates"][0]["display_reference"] == "FO-2"

    (pending,) = http(Role.ADMIN, "/reviews/pending?type=complaint").json()["items"]
    review = f"/reviews/{pending['review_id']}"
    assert http(Role.ADMIN, review).json()["complaint"]["account_name"] == "Acme"
    decided = http(
        Role.ADMIN,
        f"{review}/decision",
        {
            "decision": "request_changes",
            "comment": "Which room?",
            "expected_version": pending["version"],
        },
    )
    assert decided.json()["status"] == "recorded"
    assert decided.json()["complaint_status"] == "awaiting_customer_info"

    details = http(Role.CUSTOMER, complaint).json()
    assert details["allowed_actions"] == ["add_note", "add_files", "cancel"]
    assert details["priority"] is None
    (question,) = details["information_requests"]
    assert question["prompt"] == "Which room?"
    questions = f"/information-requests/{question['id']}"
    missing = http(Role.CUSTOMER, f"{questions}/responses", {"answers": {}})
    assert error_code(missing) == (422, "MISSING_FIELDS")
    answered = http(Role.CUSTOMER, f"{questions}/responses", {"answers": {"details": "204"}})
    assert (answered.status_code, answered.json()["status"]) == (201, "answered")

    (again,) = http(Role.ADMIN, "/reviews/pending").json()["items"]
    assert again["version"] == 2
    approved = http(
        Role.ADMIN,
        f"/reviews/{again['review_id']}/decision",
        {"decision": "approve", "expected_version": 2},
    )
    assert approved.json()["complaint_status"] == "approved"

    timeline = http(Role.CUSTOMER, f"{complaint}/timeline").json()["items"]
    assert [(entry["status"], entry["by"]) for entry in timeline] == [
        ("pending_admin_review", "customer"),
        ("awaiting_customer_info", "staff"),
        ("pending_admin_review", "customer"),
        ("approved", "staff"),
    ]
    updated = http(
        Role.ADMIN,
        f"/admin{complaint}",
        {"priority": "high", "expected_version": http(Role.ADMIN, complaint).json()["version"]},
        method="PATCH",
    )
    assert updated.json()["priority"] == "high"


def test_each_role_is_refused_what_it_must_not_do(http: Http, intake: Intake) -> None:
    complaint_id, request_id = intake.asked()
    decision = {"decision": "approve", "expected_version": 1}
    review = f"/reviews/{intake.review(complaint_id).id}"
    question = f"/information-requests/{request_id}"
    refused: list[tuple[Role, str, dict[str, Any] | None, str]] = [
        (Role.ADMIN, "/complaints", {"description": "x"}, "POST"),
        (Role.TECHNICIAN, "/complaints", {"description": "x"}, "POST"),
        (Role.ADMIN, f"{question}/responses", {"answers": {}}, "POST"),
    ]
    for role in (Role.CUSTOMER, Role.TECHNICIAN):
        refused += [
            (role, "/reviews/pending", None, "GET"),
            (role, review, None, "GET"),
            (role, f"{review}/decision", decision, "POST"),
            (role, f"{question}/cancel", {"reason": "x"}, "POST"),
            (
                role,
                f"/admin/complaints/{complaint_id}",
                {"priority": "low", "expected_version": 1},
                "PATCH",
            ),
        ]

    for role, path, body, method in refused:
        response = http(role, path, body, method=method)
        assert error_code(response) == (403, "PERMISSION_DENIED"), (role, path)


def test_a_post_needs_a_key_and_unknown_fields_are_refused(http: Http, intake: Intake) -> None:
    body = {"asset_id": str(intake.asset_id), "description": "It leaks."}

    assert http(Role.CUSTOMER, "/complaints", body, headers={}).status_code == 422
    for extra in ({"priority": "urgent"}, {"organization_id": str(uuid4())}):
        assert http(Role.CUSTOMER, "/complaints", body | extra).status_code == 400
    assert intake.counts()["Complaint"] == 1
