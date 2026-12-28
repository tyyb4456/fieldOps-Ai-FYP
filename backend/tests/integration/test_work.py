"""From an approved complaint to finished work (Doc 12, Phase 3, Part C)."""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime, time, timedelta
from decimal import Decimal
from functools import partial
from time import sleep
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.application.complaints.cancel import CancelComplaint
from app.application.complaints.read import GetComplaint, GetComplaintTimeline
from app.application.context import ActorContext
from app.application.information_requests.answer import (
    CancelInformationRequest,
    GetInformationRequest,
    ListInformationRequests,
)
from app.application.organizations.members import ChangeMember, MemberChange
from app.application.reviews.assignment_decisions import ApproveAssignment, RejectAssignment
from app.application.reviews.complaint_decisions import ApproveComplaint
from app.application.reviews.decisions import DecisionInput, DecisionResult
from app.application.reviews.read import GetReview
from app.application.reviews.report_decisions import AcceptReport, RequestReportChanges
from app.application.work_orders.blockers import EndBlocker, ReportBlocker
from app.application.work_orders.ports import (
    BlockerRecord,
    NewWorkUpdate,
    WorkOrderRecord,
    WorkUpdateRecord,
)
from app.application.work_orders.read import GetWorkOrder, ListAssignedWorkOrders
from app.application.work_orders.release import ReleaseAssignment
from app.application.work_orders.skills import (
    GetWorkOrderRequiredSkills,
    RequiredSkillInput,
    SetWorkOrderRequiredSkills,
)
from app.application.work_orders.technician import (
    WORK_IS_FINISHED,
    AddWorkUpdate,
    CompletionResult,
    StartWork,
    SubmitCompletion,
)
from app.application.work_orders.workflow import (
    CreateWorkOrder,
    FinalizeWorkOrder,
    PrepareAssignmentReview,
    RequestCompletionDetails,
)
from app.application.workflow_runs.actor import workflow_actor
from app.commands.__main__ import run
from app.common.exceptions import (
    IdempotencyKeyReusedError,
    InformationRequestNotOpenError,
    InvalidInputError,
    InvalidTransitionError,
    MissingFieldsError,
    NotFoundError,
    PermissionDeniedError,
    ReportNotFixedError,
    ReviewNotPendingError,
    StaleVersionError,
    TechnicianHasOpenAssignmentsError,
    TechnicianNotEligibleError,
    WorkflowBusyError,
    WorkOrderStateError,
)
from app.common.types import ActorType, OutboxStatus
from app.config import Settings
from app.domain.approvals.enums import ApprovalStatus, ApprovalType
from app.domain.assets.enums import SkillRequirement
from app.domain.complaints.enums import ComplaintStatus
from app.domain.complaints.rules import ComplaintAction
from app.domain.information_requests.enums import (
    InformationRequestKind,
    InformationRequestStatus,
)
from app.domain.organizations.enums import MembershipStatus, Role, StaffRole, UserStatus
from app.domain.technicians.eligibility import Ineligibility, RequirementWarning
from app.domain.technicians.enums import Proficiency, TechnicianStatus, TimeOffKind, TimeOffSource
from app.domain.work_orders.completion import CompletionContent
from app.domain.work_orders.enums import (
    AssignmentStatus,
    BlockerReason,
    CompletionOutcome,
    ValidationResult,
    WorkOrderStatus,
    WorkUpdateType,
)
from app.infrastructure.database.models import (
    ApprovalRequest,
    AuditEvent,
    CompletionSubmission,
    InformationRequest,
    OrganizationMember,
    OutboxEvent,
    ServiceRegion,
    Skill,
    TechnicianAssignment,
    TechnicianProfile,
    TechnicianRegion,
    TechnicianSkill,
    TechnicianTimeOff,
    TechnicianWorkHours,
    User,
    WorkflowRun,
    WorkOrder,
    WorkOrderRequiredSkill,
    WorkOrderUpdate,
)
from app.infrastructure.outbox.dispatcher import SavedEvent
from app.infrastructure.outbox.writer import SqlOutbox
from app.workers.workflow import LIFECYCLE_EVENTS, direct_workflow_handlers
from tests.integration.signin import error_code
from tests.integration.test_intake import Http, Intake, key, make_intake, together
from tests.integration.workflows import runtime_for
from tests.integration.world import World, typed_reason

pytestmark = pytest.mark.integration
Factory = sessionmaker[Session]
C = ComplaintStatus
W = WorkOrderStatus

FIXED = CompletionContent(
    work_performed=("Cleaned the line.",),
    observations=("It drains.",),
    outcome=CompletionOutcome.FIXED,
)
NOT_FIXED = replace(
    FIXED, outcome=CompletionOutcome.NOT_FIXED, outcome_explanation="A part is missing."
)
INCOMPLETE = CompletionContent(work_performed=("Cleaned the line.",))


class Work:
    """Plays a complaint to the point that a test needs."""

    def __init__(self, intake: Intake) -> None:
        self.intake = intake
        self.world = intake.world
        self.uow = intake.uow
        self.session_factory = intake.session_factory
        self.admin, self.customer = intake.admin, intake.customer
        self.technician = intake.technician
        self.technician_id = intake.world.ids[TechnicianProfile]
        self.workflow = workflow_actor(intake.world.organization_id)
        self.runtime = runtime_for(self.session_factory)
        self.handlers = direct_workflow_handlers(self.runtime)
        # The complaint of the world was not made by use cases, so the graph leaves it alone.
        with self.session_factory() as session:
            self._since = session.scalar(select(func.clock_timestamp()))

    # --- The lifecycle graph --------------------------------------------------------------

    def events(self) -> list[SavedEvent]:
        """What waits for the workflow in this organization, oldest first."""
        with self.session_factory() as session:
            rows = session.scalars(
                select(OutboxEvent)
                .where(
                    OutboxEvent.organization_id == self.world.organization_id,
                    OutboxEvent.status == OutboxStatus.PENDING,
                    OutboxEvent.event_type.in_(LIFECYCLE_EVENTS),
                    OutboxEvent.created_at > self._since,
                )
                .order_by(OutboxEvent.created_at, OutboxEvent.id)
            )
            return [
                SavedEvent(
                    id=row.id,
                    organization_id=row.organization_id,
                    event_type=row.event_type,
                    aggregate_id=row.aggregate_id,
                    payload=row.payload,
                    correlation_id=row.correlation_id,
                )
                for row in rows
            ]

    def handle(self, event: SavedEvent) -> None:
        self.handlers[event.event_type](event)

    def done(self, event: SavedEvent) -> None:
        with self.session_factory.begin() as session:
            row = session.get_one(OutboxEvent, event.id)
            row.status, row.dispatched_at = OutboxStatus.DISPATCHED, datetime.now(UTC)

    def play(self) -> None:
        """Every event comes twice, in every test."""
        while events := self.events():
            for event in events:
                self.handle(event)
                before = self.intake.counts()
                self.handle(event)
                assert self.intake.counts() == before, event.event_type
                self.done(event)

    def run(self, complaint_id: UUID, number: int = 1) -> WorkflowRun:
        with self.session_factory() as session:
            return session.scalars(
                select(WorkflowRun).where(
                    WorkflowRun.complaint_id == complaint_id, WorkflowRun.run_number == number
                )
            ).one()

    # --- Getting somewhere ----------------------------------------------------------------

    def approved(self) -> UUID:
        """The complaint is approved, and an admin must choose a technician."""
        complaint_id = self.intake.create(confirm_not_duplicate=True).complaint_id
        self.intake.decide(ApproveComplaint, complaint_id)
        self.play()
        return complaint_id

    def assigned(self, technician_id: UUID | None = None) -> UUID:
        complaint_id = self.approved()
        self.assign(complaint_id, technician_id)
        return complaint_id

    def started(self) -> UUID:
        complaint_id = self.assigned()
        self.start(complaint_id)
        return complaint_id

    def reported(self, content: CompletionContent = FIXED) -> UUID:
        complaint_id = self.started()
        self.submit(complaint_id, content)
        self.play()
        return complaint_id

    def finished(self) -> UUID:
        complaint_id = self.reported()
        self.decide(AcceptReport, complaint_id)
        self.play()
        return complaint_id

    # --- One step -------------------------------------------------------------------------

    def review(self, complaint_id: UUID, approval_type: ApprovalType) -> ApprovalRequest:
        """The newest one."""
        with self.session_factory() as session:
            return session.scalars(
                select(ApprovalRequest)
                .where(
                    ApprovalRequest.complaint_id == complaint_id,
                    ApprovalRequest.approval_type == approval_type,
                )
                .order_by(ApprovalRequest.version.desc())
                .limit(1)
            ).one()

    def decide(
        self, use_case: Any, complaint_id: UUID, comment: str | None = "Because.", **options: Any
    ) -> DecisionResult:
        approval_type = (
            ApprovalType.ASSIGNMENT_REVIEW
            if use_case in (ApproveAssignment, RejectAssignment)
            else ApprovalType.REPORT_REVIEW
        )
        review = self.review(complaint_id, approval_type)
        extra = {k: options[k] for k in ("technician_id",) if k in options}
        result: DecisionResult = use_case(self.uow).execute(
            options.get("actor", self.admin),
            DecisionInput(
                review_id=review.id,
                expected_version=options.get("version", review.version),
                comment=comment,
                customer_report=options.get("customer_report"),
            ),
            idempotency_key=options.get("key", key()),
            **extra,
        )
        return result

    def assign(
        self, complaint_id: UUID, technician_id: UUID | None = None, **options: Any
    ) -> DecisionResult:
        return self.decide(
            ApproveAssignment,
            complaint_id,
            technician_id=technician_id or self.technician_id,
            **options,
        )

    def order(self, complaint_id: UUID) -> WorkOrder:
        """The newest work order."""
        with self.session_factory() as session:
            return session.scalars(
                select(WorkOrder)
                .where(WorkOrder.complaint_id == complaint_id)
                .order_by(WorkOrder.created_at.desc())
                .limit(1)
            ).one()

    def start(self, complaint_id: UUID, **options: Any) -> WorkOrderRecord:
        order = self.order(complaint_id)
        return StartWork(self.uow).execute(
            options.get("actor", self.technician),
            order.id,
            expected_version=options.get("version", order.version),
            idempotency_key=options.get("key", key()),
        )

    def note(self, complaint_id: UUID, text: str = "It hums.", **options: Any) -> WorkUpdateRecord:
        return AddWorkUpdate(self.uow).execute(
            options.get("actor", self.technician),
            self.order(complaint_id).id,
            options.get(
                "update", NewWorkUpdate(update_type=WorkUpdateType.OBSERVATION, description=text)
            ),
            idempotency_key=options.get("key", key()),
        )

    def block(
        self, complaint_id: UUID, text: str = "The new seal is missing.", **options: Any
    ) -> BlockerRecord:
        return ReportBlocker(self.uow).execute(
            options.get("actor", self.technician),
            self.order(complaint_id).id,
            reason=options.get("reason", BlockerReason.PART_MISSING),
            description=text,
            idempotency_key=options.get("key", key()),
        )

    def go_on(self, complaint_id: UUID, blocker_id: UUID, **options: Any) -> BlockerRecord:
        return EndBlocker(self.uow).execute(
            options.get("actor", self.technician),
            self.order(complaint_id).id,
            blocker_id,
            idempotency_key=options.get("key", key()),
        )

    def submit(
        self, complaint_id: UUID, content: CompletionContent = FIXED, **options: Any
    ) -> CompletionResult:
        order = self.order(complaint_id)
        return SubmitCompletion(self.uow).execute(
            options.get("actor", self.technician),
            order.id,
            content,
            expected_version=options.get("version", order.version),
            idempotency_key=options.get("key", key()),
        )

    def release(self, complaint_id: UUID, **options: Any) -> WorkOrderRecord:
        order = self.order(complaint_id)
        return ReleaseAssignment(self.uow).execute(
            options.get("actor", self.admin),
            order.id,
            reason=options.get("reason", "Fell ill."),
            expected_version=options.get("version", order.version),
            idempotency_key=options.get("key", key()),
        )

    def ask_to_cancel(self, complaint_id: UUID) -> UUID:
        result = CancelComplaint(self.uow).execute(
            self.customer,
            complaint_id,
            reason="We bought a new one.",
            expected_version=self.intake.row(complaint_id).version,
            idempotency_key=key(),
        )
        assert result.review_id is not None
        return result.review_id

    # --- Looking --------------------------------------------------------------------------

    def status(self, complaint_id: UUID) -> tuple[ComplaintStatus, WorkOrderStatus]:
        return self.intake.row(complaint_id).status, self.order(complaint_id).status

    def assignment(self, complaint_id: UUID) -> TechnicianAssignment:
        """The newest one."""
        with self.session_factory() as session:
            return session.scalars(
                select(TechnicianAssignment)
                .where(TechnicianAssignment.work_order_id == self.order(complaint_id).id)
                .order_by(TechnicianAssignment.created_at.desc())
                .limit(1)
            ).one()

    def question(self, complaint_id: UUID) -> InformationRequest:
        return self.intake.question(complaint_id)

    def latest_submission(self, complaint_id: UUID) -> UUID:
        with self.session_factory() as session:
            return session.scalars(
                select(CompletionSubmission.id)
                .where(CompletionSubmission.work_order_id == self.order(complaint_id).id)
                .order_by(CompletionSubmission.version.desc())
                .limit(1)
            ).one()

    def count(self, table: Any) -> int:
        with self.session_factory() as session:
            return (
                session.scalar(
                    select(func.count())
                    .select_from(table)
                    .where(table.organization_id == self.world.organization_id)
                )
                or 0
            )

    def change_technician(self, **values: Any) -> None:
        with self.session_factory.begin() as session:
            row = session.get_one(TechnicianProfile, self.technician_id)
            for field, value in values.items():
                setattr(row, field, value)

    def second_technician(self, *, skilled: bool = True) -> tuple[ActorContext, UUID]:
        with self.session_factory.begin() as session:
            user = User(
                email=f"second-{uuid4().hex}@example.test",
                display_name="Second",
                status=UserStatus.ACTIVE,
            )
            session.add(user)
            session.flush()
            own = {"organization_id": self.world.organization_id}
            session.add(
                OrganizationMember(
                    **own,
                    user_id=user.id,
                    role=StaffRole.TECHNICIAN,
                    status=MembershipStatus.ACTIVE,
                )
            )
            profile = TechnicianProfile(**own, user_id=user.id, employee_ref=f"T-{uuid4().hex[:6]}")
            session.add(profile)
            session.flush()
            its = {**own, "technician_profile_id": profile.id}
            session.add(TechnicianRegion(**its, service_region_id=self.world.ids[ServiceRegion]))
            session.add_all(
                TechnicianWorkHours(**its, weekday=day, start_time=time(0), end_time=time(0))
                for day in range(1, 8)
            )
            if skilled:
                session.add(
                    TechnicianSkill(
                        **its,
                        skill_id=self.world.ids[Skill],
                        proficiency=Proficiency.QUALIFIED,
                    )
                )
            return self.world.person(Role.TECHNICIAN, user_id=user.id), profile.id


@pytest.fixture
def work(session_factory: Factory, org_a: World) -> Work:
    return Work(make_intake(session_factory, org_a))


# --- The whole way ------------------------------------------------------------------------


def test_from_approval_to_the_question_whether_it_is_fixed(work: Work) -> None:
    complaint_id = work.approved()
    assert work.status(complaint_id) == (C.PENDING_ASSIGNMENT_APPROVAL, W.CREATED)
    assert work.order(complaint_id).reference == "WO-2"
    work.assign(complaint_id)
    assert work.status(complaint_id) == (C.ASSIGNED, W.ASSIGNED)
    work.start(complaint_id)
    work.note(complaint_id)
    work.submit(complaint_id)
    work.play()
    assert work.status(complaint_id) == (C.PENDING_REPORT_REVIEW, W.PENDING_REPORT_REVIEW)
    work.decide(AcceptReport, complaint_id)
    work.play()

    assert work.status(complaint_id) == (C.AWAITING_CUSTOMER_CONFIRMATION, W.COMPLETED)
    assert [new for _, new in work.intake.history(complaint_id)] == [
        C.PENDING_ADMIN_REVIEW,
        C.APPROVED,
        C.INVESTIGATION_IN_PROGRESS,
        C.PENDING_ASSIGNMENT_APPROVAL,
        C.ASSIGNED,
        C.IN_PROGRESS,
        C.PENDING_REPORT_REVIEW,
        C.AWAITING_CUSTOMER_CONFIRMATION,
    ]
    assert work.intake.events(complaint_id) == [
        "ApprovalRequested",
        "ComplaintCreated",
        "ComplaintApproved",
        "WorkOrderCreated",
        "ApprovalRequested",
        "AssignmentConfirmed",
        "WorkStarted",
        "ApprovalRequested",
        "CompletionSubmitted",
        "ReportAccepted",
        "WorkOrderCompleted",
        "InformationRequested",
    ]
    order, assignment = work.order(complaint_id), work.assignment(complaint_id)
    assert (order.started_at, order.completed_at) == (
        assignment.started_at,
        assignment.completed_at,
    )
    assert order.completed_at is not None
    assert assignment.status is AssignmentStatus.COMPLETED
    question = work.question(complaint_id)
    assert (question.kind, question.status, question.addressee_user_id) == (
        InformationRequestKind.RESOLUTION_CONFIRMATION,
        InformationRequestStatus.OPEN,
        work.world.customer_id,
    )
    assert question.due_at == order.completed_at + timedelta(days=7)
    customer_view = GetComplaint(work.uow).execute(work.customer, complaint_id)
    assert customer_view.view.confirmation_due_at == question.due_at
    assert customer_view.allowed_actions == [
        ComplaintAction.ADD_NOTE,
        ComplaintAction.ADD_FILES,
        ComplaintAction.CONFIRM_RESOLUTION,
    ]


def test_every_step_writes_an_audit_event_with_the_right_actor(work: Work) -> None:
    complaint_id = work.finished()

    order_events = work.intake.audit(work.order(complaint_id).id)
    assert [(event.action, event.actor_type, event.actor_id) for event in order_events] == [
        ("work_order.created", ActorType.WORKFLOW, None),
        ("investigation.recorded", ActorType.WORKFLOW, None),
        ("recommendation.recorded", ActorType.WORKFLOW, None),
        ("assignment.review_requested", ActorType.WORKFLOW, None),
        ("work_order.started", ActorType.USER, work.world.technician_user_id),
        ("work_order.completion_submitted", ActorType.USER, work.world.technician_user_id),
        ("work_order.completed", ActorType.WORKFLOW, None),
    ]
    decisions = [event.action for event in work.intake.audit(complaint_id)]
    assert decisions[-3:] == ["complaint.approved", "assignment.approved", "report.accepted"]


# --- The workflow ------------------------------------------------------------------------


def test_the_command_gives_the_steps_to_the_workflow_queue(
    work: Work, db_settings: Settings
) -> None:
    complaint_id = work.intake.create().complaint_id
    work.intake.decide(ApproveComplaint, complaint_id)

    # Nobody listens at the test's Redis, so the events wait in the database.
    run(["dispatch-outbox"], settings=db_settings)

    assert work.intake.row(complaint_id).status is C.APPROVED
    assert {event.event_type for event in work.events()} >= {
        "ComplaintCreated",
        "ComplaintApproved",
    }
    work.play()
    assert work.status(complaint_id) == (C.PENDING_ASSIGNMENT_APPROVAL, W.CREATED)


def test_two_copies_that_handle_one_event_have_one_effect(work: Work) -> None:
    complaint_id = work.intake.create().complaint_id
    work.intake.decide(ApproveComplaint, complaint_id)
    started = next(event for event in work.events() if event.event_type == "ComplaintCreated")

    results = together(*[lambda: work.handle(started)] * 4)

    # The others found the run busy, and would be tried again.
    assert None in results
    assert all(result is None or isinstance(result, WorkflowBusyError) for result in results)
    work.play()
    with work.session_factory() as session:
        orders = session.scalars(select(WorkOrder).where(WorkOrder.complaint_id == complaint_id))
        assert len(orders.all()) == 1


def test_an_event_that_comes_too_late_changes_nothing(work: Work) -> None:
    complaint_id = work.intake.create().complaint_id
    work.intake.decide(ApproveComplaint, complaint_id)
    work.intake.set(complaint_id, status=C.CANCELLED)
    before = work.intake.counts()

    work.play()

    assert work.intake.counts() == before
    assert work.intake.row(complaint_id).status is C.CANCELLED


def test_the_workflow_can_do_nothing_but_its_steps(work: Work, org_b: World) -> None:
    complaint_id = work.approved()

    with pytest.raises(PermissionDeniedError):
        work.assign(complaint_id, actor=work.workflow)
    with pytest.raises(PermissionDeniedError):
        work.release(complaint_id, actor=work.workflow)
    for use_case in (CreateWorkOrder, PrepareAssignmentReview):
        for person in (work.admin, work.technician, work.customer):
            with pytest.raises(PermissionDeniedError):
                use_case(work.uow).execute(person, complaint_id, idempotency_key=key())
        with pytest.raises(NotFoundError):
            use_case(work.uow).execute(
                workflow_actor(org_b.organization_id), complaint_id, idempotency_key=key()
            )


def test_work_is_not_finished_without_an_accepted_report(work: Work) -> None:
    complaint_id = work.reported()

    with pytest.raises(WorkOrderStateError):
        FinalizeWorkOrder(work.uow).execute(
            work.workflow, work.order(complaint_id).id, idempotency_key=key()
        )

    assert work.status(complaint_id)[0] is C.PENDING_REPORT_REVIEW


# --- Choosing a technician ----------------------------------------------------------------


def test_the_review_shows_who_can_do_the_job_and_why_others_cannot(work: Work) -> None:
    _, unskilled = work.second_technician(skilled=False)
    complaint_id = work.approved()
    review_id = work.review(complaint_id, ApprovalType.ASSIGNMENT_REVIEW).id

    details = GetReview(work.uow).execute(work.admin, review_id)

    assert details.technicians is not None
    assert [a.technician_id for a in details.technicians.eligible] == [work.technician_id]
    (refused,) = details.technicians.not_eligible
    assert (refused.technician_id, refused.reasons, refused.missing_skills) == (
        unskilled,
        (Ineligibility.MISSING_SKILL,),
        ("PUMPS",),
    )
    assert details.technicians.warnings == ()
    work.assign(complaint_id)
    # Decided: what would be possible now says nothing about the decision.
    assert GetReview(work.uow).execute(work.admin, review_id).technicians is None


def test_a_job_without_required_skills_has_a_warning(work: Work) -> None:
    complaint_id = work.approved()
    order = work.order(complaint_id)
    SetWorkOrderRequiredSkills(work.uow).execute(
        work.admin, order.id, [], expected_version=order.version
    )

    review = work.review(complaint_id, ApprovalType.ASSIGNMENT_REVIEW)
    technicians = GetReview(work.uow).execute(work.admin, review.id).technicians

    assert technicians is not None
    assert technicians.warnings == (RequirementWarning.NO_REQUIRED_SKILLS,)
    work.assign(complaint_id)
    snapshot = work.assignment(complaint_id).criteria_snapshot or {}
    assert snapshot["warnings"] == ["no_required_skills"]


def test_the_review_exists_also_when_nobody_is_eligible(work: Work) -> None:
    work.change_technician(status=TechnicianStatus.INACTIVE)
    complaint_id = work.approved()

    review = work.review(complaint_id, ApprovalType.ASSIGNMENT_REVIEW)
    technicians = GetReview(work.uow).execute(work.admin, review.id).technicians

    assert (review.status, review.work_order_id, review.technician_assignment_id) == (
        ApprovalStatus.PENDING,
        work.order(complaint_id).id,
        None,
    )
    assert technicians is not None
    assert technicians.eligible == ()
    assert technicians.not_eligible[0].reasons == (Ineligibility.TECHNICIAN_INACTIVE,)


def _takes_leave(work: Work) -> None:
    with work.session_factory.begin() as session:
        session.add(
            TechnicianTimeOff(
                organization_id=work.world.organization_id,
                technician_profile_id=work.technician_id,
                starts_at=datetime.now(UTC) - timedelta(hours=1),
                ends_at=datetime.now(UTC) + timedelta(days=1),
                kind=TimeOffKind.LEAVE,
                source=TimeOffSource.ADMIN,
                created_by_user_id=work.world.admin_id,
            )
        )


def _loses_the_skill(work: Work) -> None:
    with work.session_factory.begin() as session:
        session.delete(session.get_one(TechnicianSkill, work.world.ids[TechnicianSkill]))


def _moves_away(work: Work) -> None:
    with work.session_factory.begin() as session:
        session.delete(session.get_one(TechnicianRegion, work.world.ids[TechnicianRegion]))


def _account_is_switched_off(work: Work) -> None:
    with work.session_factory.begin() as session:
        session.scalars(
            select(OrganizationMember).where(
                OrganizationMember.user_id == work.world.technician_user_id
            )
        ).one().status = MembershipStatus.INACTIVE


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        (
            lambda work: work.change_technician(status=TechnicianStatus.INACTIVE),
            Ineligibility.TECHNICIAN_INACTIVE,
        ),
        (_takes_leave, Ineligibility.ON_TIME_OFF),
        (_loses_the_skill, Ineligibility.MISSING_SKILL),
        (_moves_away, Ineligibility.REGION_NOT_COVERED),
        (_account_is_switched_off, Ineligibility.ACCOUNT_NOT_ACTIVE),
    ],
)
def test_the_rules_run_again_when_the_admin_decides(
    work: Work, change: Callable[[Work], None], reason: Ineligibility
) -> None:
    """The list that the admin saw may be old."""
    complaint_id = work.approved()
    change(work)
    before = work.intake.counts()

    with pytest.raises(TechnicianNotEligibleError) as error:
        work.assign(complaint_id)

    assert error.value.details["reasons"] == [reason]
    assert work.intake.counts() == before
    assert work.status(complaint_id) == (C.PENDING_ASSIGNMENT_APPROVAL, W.CREATED)


def test_an_assignment_is_saved_with_everything_that_belongs_to_it(work: Work) -> None:
    complaint_id, same = work.approved(), key()

    first = work.assign(complaint_id, key=same)

    assert work.assign(complaint_id, key=same) == first
    with pytest.raises(IdempotencyKeyReusedError):
        work.assign(complaint_id, uuid4(), key=same)
    assignment = work.assignment(complaint_id)
    assert (assignment.status, assignment.proposed_by_user_id) == (
        AssignmentStatus.APPROVED,
        work.world.admin_id,
    )
    assert assignment.criteria_snapshot is not None
    assert assignment.criteria_snapshot["required_skills"] == {"PUMPS": "required"}
    review = work.review(complaint_id, ApprovalType.ASSIGNMENT_REVIEW)
    assert (review.status, review.technician_assignment_id) == (
        ApprovalStatus.APPROVED,
        assignment.id,
    )
    with pytest.raises(ReviewNotPendingError):
        work.assign(complaint_id)


def test_technicians_of_others_do_not_exist(work: Work, org_b: World) -> None:
    complaint_id = work.approved()

    for technician_id in (org_b.ids[TechnicianProfile], uuid4()):
        with pytest.raises(NotFoundError):
            work.assign(complaint_id, technician_id)


def test_after_a_rejection_the_admin_is_asked_again(work: Work) -> None:
    complaint_id = work.approved()
    with pytest.raises(InvalidInputError):
        work.decide(RejectAssignment, complaint_id, comment=" ")

    work.decide(RejectAssignment, complaint_id, "Nobody I trust with this.")
    assert work.status(complaint_id) == (C.INVESTIGATION_IN_PROGRESS, W.CREATED)
    work.play()

    review = work.review(complaint_id, ApprovalType.ASSIGNMENT_REVIEW)
    assert (review.version, review.status) == (2, ApprovalStatus.PENDING)
    timeline = GetComplaintTimeline(work.uow).execute(work.customer, complaint_id, limit=50)
    assert "trust" not in str(timeline)
    work.assign(complaint_id)


def test_the_required_skills_of_one_job_can_change_until_someone_has_it(
    work: Work, org_b: World
) -> None:
    complaint_id = work.approved()
    order = work.order(complaint_id)
    skill_id = work.world.ids[Skill]
    change = partial(SetWorkOrderRequiredSkills(work.uow).execute, work.admin, order.id)
    required = [RequiredSkillInput(skill_id, SkillRequirement.REQUIRED)]
    preferred = [RequiredSkillInput(skill_id, SkillRequirement.PREFERRED)]

    changed = change(preferred, expected_version=order.version)

    assert [(s.code, s.requirement) for s in changed.skills] == [
        ("PUMPS", SkillRequirement.PREFERRED)
    ]
    assert changed.version == order.version + 1
    assert change(preferred, expected_version=changed.version) == changed
    assert GetWorkOrderRequiredSkills(work.uow).execute(work.admin, order.id) == changed
    (audit,) = [
        event
        for event in work.intake.audit(order.id)
        if event.action == "work_order.required_skills_changed"
    ]
    assert audit.changes == {"old": {"PUMPS": "required"}, "new": {"PUMPS": "preferred"}}
    with pytest.raises(StaleVersionError):
        change(required, expected_version=order.version)
    foreign = [RequiredSkillInput(org_b.ids[Skill], SkillRequirement.REQUIRED)]
    with pytest.raises(InvalidInputError):
        change(foreign, expected_version=changed.version)
    work.assign(complaint_id)
    with pytest.raises(WorkOrderStateError):
        change(required, expected_version=work.order(complaint_id).version)


# --- The technician's work ----------------------------------------------------------------


def test_work_starts_once(work: Work) -> None:
    complaint_id, same = work.assigned(), key()
    version = work.order(complaint_id).version

    first = work.start(complaint_id, key=same, version=version)

    assert work.start(complaint_id, key=same, version=version) == first
    assert work.status(complaint_id) == (C.IN_PROGRESS, W.IN_PROGRESS)
    assert work.assignment(complaint_id).status is AssignmentStatus.ACTIVE
    with pytest.raises(StaleVersionError):
        work.start(complaint_id, version=version)
    with pytest.raises(WorkOrderStateError):
        work.start(complaint_id)


def test_only_the_assigned_technician_does_the_work(work: Work, org_b: World) -> None:
    complaint_id = work.started()
    other, _ = work.second_technician()
    # Sees every work order, but is not the one who does this one.
    admin_and_technician = replace(
        other, permissions=other.permissions | work.admin.permissions, roles=frozenset(Role)
    )

    for actor in (other, org_b.person(Role.TECHNICIAN), admin_and_technician):
        for step in (work.start, work.note, work.submit):
            with pytest.raises(NotFoundError):
                step(complaint_id, actor=actor)
        listed = ListAssignedWorkOrders(work.uow).execute(actor, limit=10)
        assert work.order(complaint_id).id not in {job.work_order.id for job in listed}
    for actor in (work.admin, work.customer):
        for step in (work.start, work.note, work.submit):
            with pytest.raises(PermissionDeniedError):
                step(complaint_id, actor=actor)


def test_an_update_is_saved_as_it_was_sent(work: Work) -> None:
    complaint_id, same = work.started(), key()
    measured = NewWorkUpdate(
        update_type=WorkUpdateType.MEASUREMENT,
        description="Discharge pressure",
        value=Decimal("280.10"),
        unit="psi",
        observed_at=datetime.now(UTC),
    )

    saved = work.note(complaint_id, update=measured, key=same)

    assert work.note(complaint_id, update=measured, key=same) == saved
    assert (str(saved.value), saved.unit, saved.author_name) == ("280.10", "psi", "Technician")
    order = work.order(complaint_id)
    details = GetWorkOrder(work.uow).execute(work.technician, order.id)
    assert details.updates == [saved]
    assert "pressure" not in str(
        [event.changes for event in work.intake.audit(order.id)]
    )  # The audit log says that there is an update, not what it says.


def test_updates_belong_to_the_time_of_the_work(work: Work) -> None:
    complaint_id = work.assigned()
    with pytest.raises(WorkOrderStateError):
        work.note(complaint_id)
    work.start(complaint_id)
    work.submit(complaint_id, INCOMPLETE)
    work.note(complaint_id)
    work.submit(complaint_id)
    with pytest.raises(WorkOrderStateError):
        work.note(complaint_id)


def test_an_incomplete_report_leads_to_a_question(work: Work) -> None:
    complaint_id, same = work.started(), key()
    version = work.order(complaint_id).version

    first = work.submit(complaint_id, INCOMPLETE, key=same, version=version)

    assert work.submit(complaint_id, INCOMPLETE, key=same, version=version) == first
    assert (first.validation_result, list(first.missing_fields), first.status) == (
        ValidationResult.INCOMPLETE,
        ["observations", "outcome"],
        W.AWAITING_COMPLETION_DETAILS,
    )
    work.play()
    question = work.question(complaint_id)
    assert (question.kind, question.addressee_user_id) == (
        InformationRequestKind.COMPLETION_DETAILS,
        work.world.technician_user_id,
    )
    assert [spec["key"] for spec in question.fields] == [
        "observations",
        "outcome",
        "outcome_explanation",
    ]

    with pytest.raises(MissingFieldsError):  # Why is it not fixed?
        work.intake.answer(
            question.id,
            actor=work.technician,
            answers={"observations": "Broken.", "outcome": "not_fixed"},
        )
    assert work.question(complaint_id).status is InformationRequestStatus.OPEN
    answered = work.intake.answer(
        question.id,
        actor=work.technician,
        answers={"observations": "It drains.\nNo noise.", "outcome": "fixed"},
    )

    assert answered.complaint_status is C.PENDING_REPORT_REVIEW
    review = work.review(complaint_id, ApprovalType.REPORT_REVIEW)
    report = GetReview(work.uow).execute(work.admin, review.id).report
    assert report is not None
    assert (report.version, report.validation_result) == (2, ValidationResult.COMPLETE)
    assert report.content == replace(FIXED, observations=("It drains.", "No noise."))
    # One transaction saves all three, with the same time, so their order is not defined.
    assert sorted(work.intake.events(complaint_id)[-3:]) == [
        "ApprovalRequested",
        "CompletionSubmitted",
        "InformationRequestAnswered",
    ]


def test_a_second_report_must_be_complete_and_ends_the_question(work: Work) -> None:
    complaint_id = work.reported(INCOMPLETE)
    before = work.count(CompletionSubmission)

    with pytest.raises(MissingFieldsError) as error:
        work.submit(complaint_id, INCOMPLETE)
    assert error.value.details == {"missing_fields": ["observations", "outcome"]}
    assert work.count(CompletionSubmission) == before
    work.submit(complaint_id)

    question = work.question(complaint_id)
    assert question.status is InformationRequestStatus.CLOSED
    with pytest.raises(InformationRequestNotOpenError):
        work.intake.answer(question.id, actor=work.technician, answers={"outcome": "fixed"})


def test_nothing_is_asked_when_the_complete_report_was_faster(work: Work) -> None:
    complaint_id = work.started()
    work.submit(complaint_id, INCOMPLETE)
    work.submit(complaint_id)
    before = work.count(InformationRequest)

    work.play()

    assert work.count(InformationRequest) == before


def test_only_the_technician_answers_their_question(work: Work, org_b: World) -> None:
    complaint_id = work.reported(INCOMPLETE)
    question_id = work.question(complaint_id).id
    other, _ = work.second_technician()
    answers = {"observations": "It drains.", "outcome": "fixed"}
    admin = replace(work.admin, permissions=work.admin.permissions | work.technician.permissions)

    with pytest.raises(PermissionDeniedError):
        work.intake.answer(question_id, actor=admin, answers=answers)
    for stranger in (other, work.customer, org_b.person(Role.TECHNICIAN)):
        with pytest.raises(NotFoundError):
            work.intake.answer(question_id, actor=stranger, answers=answers)


def test_a_cancelled_question_to_the_technician_changes_nothing_else(work: Work) -> None:
    complaint_id = work.reported(INCOMPLETE)

    CancelInformationRequest(work.uow).execute(
        work.admin,
        work.question(complaint_id).id,
        reason="We talked on the phone.",
        idempotency_key=key(),
    )

    assert work.status(complaint_id)[0] is C.AWAITING_COMPLETION_DETAILS
    work.submit(complaint_id)
    assert work.status(complaint_id)[0] is C.PENDING_REPORT_REVIEW


def test_the_question_whether_it_is_fixed_cannot_be_cancelled(work: Work) -> None:
    complaint_id = work.finished()

    with pytest.raises(InvalidTransitionError):
        CancelInformationRequest(work.uow).execute(
            work.admin, work.question(complaint_id).id, reason="No.", idempotency_key=key()
        )

    assert work.question(complaint_id).status is InformationRequestStatus.OPEN


def test_a_report_cannot_name_a_file_that_does_not_exist(work: Work) -> None:
    complaint_id = work.started()
    order = work.order(complaint_id)

    with pytest.raises(InvalidInputError):
        SubmitCompletion(work.uow).execute(
            work.technician,
            order.id,
            FIXED,
            evidence_ids=[uuid4()],
            expected_version=order.version,
            idempotency_key=key(),
        )


# --- The admin reviews the report ---------------------------------------------------------


def test_an_admin_cannot_accept_that_it_is_not_fixed(work: Work) -> None:
    complaint_id = work.reported(NOT_FIXED)
    before = work.intake.counts()

    with pytest.raises(ReportNotFixedError):
        work.decide(AcceptReport, complaint_id)

    assert work.intake.counts() == before
    review = work.review(complaint_id, ApprovalType.REPORT_REVIEW)
    assert review.status is ApprovalStatus.PENDING


def test_a_report_can_be_sent_back_to_the_technician(work: Work) -> None:
    complaint_id = work.reported(NOT_FIXED)
    with pytest.raises(InvalidInputError):
        work.decide(RequestReportChanges, complaint_id, comment=None)

    work.decide(RequestReportChanges, complaint_id, "Try the spare part in the van.")

    assert work.status(complaint_id) == (C.IN_PROGRESS, W.IN_PROGRESS)
    assert work.assignment(complaint_id).status is AssignmentStatus.ACTIVE
    question = work.question(complaint_id)
    assert (question.kind, question.prompt) == (
        InformationRequestKind.REPORT_CORRECTION,
        "Try the spare part in the van.",
    )
    # What an admin writes to a technician is not for the customer.
    timeline = GetComplaintTimeline(work.uow).execute(work.customer, complaint_id, limit=50)
    assert "spare" not in str(timeline)
    with pytest.raises(NotFoundError):
        GetInformationRequest(work.uow).execute(work.customer, question.id)
    with pytest.raises(InvalidInputError):
        work.intake.answer(question.id, actor=work.technician, answers={})

    work.intake.answer(question.id, actor=work.technician, answers={"outcome": "fixed"})

    review = work.review(complaint_id, ApprovalType.REPORT_REVIEW)
    assert (review.version, review.status) == (2, ApprovalStatus.PENDING)
    work.decide(AcceptReport, complaint_id)
    work.play()
    assert work.status(complaint_id) == (C.AWAITING_CUSTOMER_CONFIRMATION, W.COMPLETED)


# --- Releasing a technician ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("arrange", "had_started"),
    [
        (lambda work: work.assigned(), False),
        (lambda work: work.started(), True),
        (lambda work: work.reported(INCOMPLETE), True),
        (lambda work: work.reported(NOT_FIXED), True),
    ],
    ids=["assigned", "in_progress", "awaiting_completion_details", "not_fixed"],
)
def test_a_release_makes_room_for_another_technician(
    work: Work, arrange: Callable[[Work], UUID], had_started: bool
) -> None:
    complaint_id = arrange(work)
    started_at, same = work.order(complaint_id).started_at, key()
    version = work.order(complaint_id).version

    released = work.release(complaint_id, key=same, version=version)

    assert work.release(complaint_id, key=same, version=version) == released
    assert work.status(complaint_id) == (C.INVESTIGATION_IN_PROGRESS, W.CREATED)
    assert work.assignment(complaint_id).status is AssignmentStatus.CANCELLED
    with work.session_factory() as session:
        assert not session.scalars(
            select(InformationRequest).where(
                InformationRequest.complaint_id == complaint_id,
                InformationRequest.status == InformationRequestStatus.OPEN,
            )
        ).all()
        reports = session.scalars(
            select(ApprovalRequest).where(
                ApprovalRequest.complaint_id == complaint_id,
                ApprovalRequest.approval_type == ApprovalType.REPORT_REVIEW,
            )
        )
        assert all(review.status is ApprovalStatus.CANCELLED for review in reports)
    audit = work.intake.audit(work.order(complaint_id).id)[-1]
    assert audit.action == "assignment.released"
    assert typed_reason(work.intake.session_factory, audit) == "Fell ill."
    timeline = GetComplaintTimeline(work.uow).execute(work.customer, complaint_id, limit=50)
    assert "Fell ill" not in str(timeline)

    # The event brings the question to the admin again.
    work.play()
    assert work.status(complaint_id) == (C.PENDING_ASSIGNMENT_APPROVAL, W.CREATED)
    second, second_id = work.second_technician()
    work.assign(complaint_id, second_id)
    # Part B uses this to know that work has started, so it must survive.
    assert work.order(complaint_id).started_at == started_at
    allowed = GetComplaint(work.uow).execute(work.customer, complaint_id).allowed_actions
    assert (ComplaintAction.ASK_TO_CANCEL in allowed) is had_started
    assert (ComplaintAction.CANCEL in allowed) is not had_started
    work.start(complaint_id, actor=second)
    if had_started:
        assert work.order(complaint_id).started_at == started_at
    work.submit(complaint_id, actor=second)


def test_a_fixed_report_is_reviewed_and_not_released(work: Work) -> None:
    complaint_id = work.reported(FIXED)

    with pytest.raises(WorkOrderStateError):
        work.release(complaint_id)
    work.decide(AcceptReport, complaint_id)
    with pytest.raises(WorkOrderStateError):
        work.release(complaint_id)
    work.play()
    with pytest.raises(WorkOrderStateError):
        work.release(complaint_id)


def test_a_release_needs_a_reason_the_current_version_and_a_technician(work: Work) -> None:
    complaint_id = work.approved()
    with pytest.raises(WorkOrderStateError):
        work.release(complaint_id)
    work.assign(complaint_id)
    with pytest.raises(InvalidInputError):
        work.release(complaint_id, reason="  ")
    with pytest.raises(StaleVersionError):
        work.release(complaint_id, version=1)


def test_a_released_technician_loses_access_at_once(work: Work) -> None:
    complaint_id = work.started()
    work.note(complaint_id, "The belt is worn.")
    work.submit(complaint_id, INCOMPLETE)
    work.play()
    order_id, question_id = work.order(complaint_id).id, work.question(complaint_id).id

    work.release(complaint_id)

    for read in (
        lambda: GetWorkOrder(work.uow).execute(work.technician, order_id),
        lambda: GetComplaint(work.uow).execute(work.technician, complaint_id),
        lambda: GetInformationRequest(work.uow).execute(work.technician, question_id),
        lambda: work.start(complaint_id),
        lambda: work.note(complaint_id),
        lambda: work.submit(complaint_id),
    ):
        with pytest.raises(NotFoundError):
            read()
    work.play()
    second, second_id = work.second_technician()
    work.assign(complaint_id, second_id)
    # The next one goes on with what is known.
    seen = GetWorkOrder(work.uow).execute(second, order_id)
    assert [update.description for update in seen.updates] == ["The belt is worn."]
    assert [report.version for report in seen.reports] == [1]
    assert seen.history == ()
    history = GetWorkOrder(work.uow).execute(work.admin, order_id).history
    assert [row.status for row in history] == [
        AssignmentStatus.CANCELLED,
        AssignmentStatus.APPROVED,
    ]


def test_a_released_technician_keeps_the_earlier_job_they_finished(work: Work) -> None:
    complaint_id = work.finished()
    first_order = work.order(complaint_id).id
    # A second round by hand. The run has ended, so the steps of the workflow are taken here.
    work.intake.set(complaint_id, status=C.APPROVED)
    CreateWorkOrder(work.uow).execute(work.workflow, complaint_id, idempotency_key=key())
    PrepareAssignmentReview(work.uow).execute(work.workflow, complaint_id, idempotency_key=key())
    work.assign(complaint_id)
    work.start(complaint_id)
    work.submit(complaint_id, INCOMPLETE)
    RequestCompletionDetails(work.uow).execute(
        work.workflow, work.latest_submission(complaint_id), idempotency_key=key()
    )
    second_order, question_id = work.order(complaint_id).id, work.question(complaint_id).id
    assert second_order != first_order

    work.release(complaint_id)

    GetWorkOrder(work.uow).execute(work.technician, first_order)
    seen = GetComplaint(work.uow).execute(work.technician, complaint_id)
    assert [link.id for link in seen.view.work_orders] == [first_order]
    with pytest.raises(NotFoundError):
        GetWorkOrder(work.uow).execute(work.technician, second_order)
    with pytest.raises(NotFoundError):
        GetInformationRequest(work.uow).execute(work.technician, question_id)
    mine = ListInformationRequests(work.uow).execute(work.technician, limit=100)
    assert question_id not in {row.id for row in mine}
    listed = ListAssignedWorkOrders(work.uow).execute(work.technician, limit=10)
    assert [job.work_order.id for job in listed] == [first_order]


# --- A customer who asked to cancel -------------------------------------------------------


def test_finished_work_answers_the_request_to_cancel(work: Work) -> None:
    complaint_id = work.started()
    request_id = work.ask_to_cancel(complaint_id)

    work.submit(complaint_id, FIXED)

    request = work.review(complaint_id, ApprovalType.CANCELLATION_REQUEST)
    assert (request.id, request.status, request.closed_reason) == (
        request_id,
        ApprovalStatus.CANCELLED,
        WORK_IS_FINISHED,
    )
    audit = work.intake.audit(work.order(complaint_id).id)[-1]
    assert (audit.changes or {})["closed_cancellation_request"] == str(request_id)


def test_the_request_to_cancel_stays_open_in_every_other_case(work: Work) -> None:
    complaint_id = work.started()
    work.ask_to_cancel(complaint_id)

    def is_open() -> bool:
        request = work.review(complaint_id, ApprovalType.CANCELLATION_REQUEST)
        return request.status is ApprovalStatus.PENDING and request.closed_reason is None

    work.submit(complaint_id, INCOMPLETE)
    assert is_open()
    work.submit(complaint_id, NOT_FIXED)
    assert is_open()
    work.release(complaint_id)
    assert is_open()


# --- At the same time ---------------------------------------------------------------------


def _names(results: list[Any]) -> list[str]:
    return sorted(type(result).__name__ for result in results)


def test_of_two_admins_exactly_one_chooses(work: Work) -> None:
    _, second_id = work.second_technician()
    for _ in range(5):
        complaint_id = work.approved()

        results = together(
            partial(work.assign, complaint_id),
            partial(work.assign, complaint_id, second_id),
        )

        assert _names(results) == ["DecisionResult", "ReviewNotPendingError"]
        with work.session_factory() as session:
            rows = session.scalars(
                select(TechnicianAssignment).where(
                    TechnicianAssignment.work_order_id == work.order(complaint_id).id
                )
            ).all()
        assert len(rows) == 1


def test_a_technician_at_their_limit_gets_one_of_two_jobs(work: Work) -> None:
    for limit in range(1, 5):
        work.change_technician(max_active_jobs=limit)
        first, second = work.approved(), work.approved()

        results = together(partial(work.assign, first), partial(work.assign, second))

        assert _names(results) == ["DecisionResult", "TechnicianNotEligibleError"]
        (refused,) = [r for r in results if isinstance(r, TechnicianNotEligibleError)]
        assert refused.details["reasons"] == [Ineligibility.JOB_CAP_REACHED]


def test_nobody_gets_a_job_while_their_access_is_switched_off(work: Work) -> None:
    with work.session_factory() as session:
        member_id = session.scalars(
            select(OrganizationMember.id).where(
                OrganizationMember.user_id == work.world.technician_user_id
            )
        ).one()
    for _ in range(5):
        complaint_id = work.approved()
        with work.session_factory.begin() as session:
            member = session.get_one(OrganizationMember, member_id)
            member.status = MembershipStatus.ACTIVE
        version = _version(work, member_id)

        results = together(
            partial(work.assign, complaint_id),
            partial(
                ChangeMember(work.uow).execute,
                work.admin,
                member_id,
                MemberChange(
                    status=MembershipStatus.INACTIVE, reason="Left.", expected_version=version
                ),
            ),
        )

        # Whoever is first wins. Both together would leave a job with nobody who can do it.
        assigned, switched_off = results
        if isinstance(assigned, DecisionResult):
            assert isinstance(switched_off, TechnicianHasOpenAssignmentsError)
            work.release(complaint_id)
        else:
            assert isinstance(assigned, TechnicianNotEligibleError)
            assert assigned.details["reasons"] == [Ineligibility.ACCOUNT_NOT_ACTIVE]


def test_access_is_not_switched_off_while_a_job_is_being_assigned(work: Work) -> None:
    """The same race, but always in the order that is dangerous."""
    with work.session_factory() as session:
        member_id = session.scalars(
            select(OrganizationMember.id).where(
                OrganizationMember.user_id == work.world.technician_user_id
            )
        ).one()
    change = MemberChange(
        status=MembershipStatus.INACTIVE,
        reason="Left.",
        expected_version=_version(work, member_id),
    )
    with ThreadPoolExecutor(1) as pool, work.uow(work.admin) as uow:
        uow.technicians.lock_for_assignment(work.technician_id)
        waiting = pool.submit(ChangeMember(work.uow).execute, work.admin, member_id, change)
        sleep(0.5)
        assert not waiting.done()
        uow.commit()
        assert waiting.result(timeout=10).status is MembershipStatus.INACTIVE


def _version(work: Work, member_id: UUID) -> int:
    with work.session_factory() as session:
        return session.get_one(OrganizationMember, member_id).version


def test_a_release_and_a_report_at_the_same_time_have_one_winner(work: Work) -> None:
    for _ in range(6):
        complaint_id = work.started()

        submitted, released = together(
            partial(work.submit, complaint_id, FIXED), partial(work.release, complaint_id)
        )

        if isinstance(submitted, CompletionResult):
            # The release saw a version that is old now.
            assert isinstance(released, StaleVersionError)
            assert work.status(complaint_id)[0] is C.PENDING_REPORT_REVIEW
        else:
            # The technician waited for the lock, and does not read what was true before.
            assert isinstance(submitted, NotFoundError)
            assert isinstance(released, WorkOrderRecord)
            assert work.status(complaint_id)[0] is C.INVESTIGATION_IN_PROGRESS


def test_a_technician_who_waited_for_the_lock_is_checked_again(work: Work) -> None:
    """The same race, but always in the order that is dangerous: released first."""
    for step in (work.start, work.note, work.submit):
        complaint_id = work.assigned() if step == work.start else work.started()
        with work.uow(work.admin) as uow:
            uow.lifecycle.get(complaint_id, lock=True)
            order = uow.work.get(work.order(complaint_id).id, lock=True)
            assignment = uow.work.open_assignment(order.id)
            assert assignment is not None

            def act(step: Any = step, complaint_id: UUID = complaint_id) -> Any:
                return step(complaint_id)

            with ThreadPoolExecutor(1) as pool:
                waiting = pool.submit(act)
                sleep(0.5)
                assert not waiting.done()
                uow.work.change_assignment_status(assignment.id, AssignmentStatus.CANCELLED, {})
                uow.commit()
                with pytest.raises(NotFoundError):
                    waiting.result(timeout=10)


def test_two_starts_at_the_same_time_are_one_start(work: Work) -> None:
    complaint_id = work.assigned()

    results = together(*[partial(work.start, complaint_id)] * 2)

    assert _names(results) == ["StaleVersionError", "WorkOrderRecord"]


# --- All or nothing -----------------------------------------------------------------------


@pytest.mark.parametrize(
    "step",
    [
        "create_work_order",
        "prepare_review",
        "approve",
        "reject",
        "start",
        "complete",
        "ask_for_details",
        "answer",
        "accept",
        "request_changes",
        "release",
        "finalize",
    ],
)
def test_a_failure_in_the_middle_leaves_nothing_behind(
    work: Work, step: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    act: Callable[[], Any]
    if step in ("create_work_order", "prepare_review"):
        complaint_id = work.intake.create().complaint_id
        work.intake.decide(ApproveComplaint, complaint_id)
        if step == "prepare_review":
            CreateWorkOrder(work.uow).execute(work.workflow, complaint_id, idempotency_key=key())
        use_case = CreateWorkOrder if step == "create_work_order" else PrepareAssignmentReview
        act = partial(
            use_case(work.uow).execute, work.workflow, complaint_id, idempotency_key=key()
        )
    elif step in ("approve", "reject"):
        complaint_id = work.approved()
        act = (
            partial(work.assign, complaint_id)
            if step == "approve"
            else partial(work.decide, RejectAssignment, complaint_id)
        )
    elif step == "start":
        complaint_id = work.assigned()
        act = partial(work.start, complaint_id)
    elif step in ("complete", "release"):
        complaint_id = work.started()
        work.ask_to_cancel(complaint_id)
        act = partial(work.submit if step == "complete" else work.release, complaint_id)
    elif step == "ask_for_details":
        complaint_id = work.started()
        work.submit(complaint_id, INCOMPLETE)
        submission = work.latest_submission(complaint_id)
        act = partial(
            RequestCompletionDetails(work.uow).execute,
            work.workflow,
            submission,
            idempotency_key=key(),
        )
    elif step == "answer":
        complaint_id = work.reported(INCOMPLETE)
        act = partial(
            work.intake.answer,
            work.question(complaint_id).id,
            actor=work.technician,
            answers={"observations": "It drains.", "outcome": "fixed"},
        )
    else:
        complaint_id = work.reported()
        if step == "finalize":
            work.decide(AcceptReport, complaint_id)
            act = partial(
                FinalizeWorkOrder(work.uow).execute,
                work.workflow,
                work.order(complaint_id).id,
                idempotency_key=key(),
            )
        else:
            decision = AcceptReport if step == "accept" else RequestReportChanges
            act = partial(work.decide, decision, complaint_id)

    def everything() -> tuple[Any, ...]:
        extra = (WorkOrder, TechnicianAssignment, CompletionSubmission, WorkOrderUpdate)
        with work.session_factory() as session:
            rows = [
                sorted((row.id, row.version, row.status) for row in found)
                for found in (
                    session.scalars(
                        select(WorkOrder).where(WorkOrder.complaint_id == complaint_id)
                    ).all(),
                    session.scalars(
                        select(ApprovalRequest).where(ApprovalRequest.complaint_id == complaint_id)
                    ).all(),
                    session.scalars(
                        select(InformationRequest).where(
                            InformationRequest.complaint_id == complaint_id
                        )
                    ).all(),
                )
            ]
        return (
            work.intake.counts(),
            [work.count(table) for table in (*extra, WorkOrderRequiredSkill)],
            work.intake.row(complaint_id).status,
            rows,
        )

    before = everything()
    saved = SqlOutbox.add

    def save_and_fail(self: SqlOutbox, **values: Any) -> UUID:
        saved(self, **values)
        self._session.flush()
        raise RuntimeError("the power went out")

    monkeypatch.setattr(SqlOutbox, "add", save_and_fail)
    with pytest.raises(RuntimeError, match="power"):
        act()

    assert everything() == before
    monkeypatch.setattr(SqlOutbox, "add", saved)
    act()  # The same request works when the power is back.


# --- Who may do what ----------------------------------------------------------------------


def test_another_organization_reaches_nothing(work: Work, org_b: World) -> None:
    complaint_id = work.reported(NOT_FIXED)
    order_id = work.order(complaint_id).id
    foreign_admin = org_b.person(Role.ADMIN)
    foreign_technician = org_b.person(Role.TECHNICIAN)

    for act in (
        lambda: GetWorkOrder(work.uow).execute(foreign_admin, order_id),
        lambda: GetWorkOrder(work.uow).execute(foreign_technician, order_id),
        lambda: GetWorkOrderRequiredSkills(work.uow).execute(foreign_admin, order_id),
        lambda: SetWorkOrderRequiredSkills(work.uow).execute(
            foreign_admin, order_id, [], expected_version=1
        ),
        lambda: work.release(complaint_id, actor=foreign_admin),
        lambda: work.decide(AcceptReport, complaint_id, actor=foreign_admin),
        lambda: work.decide(RequestReportChanges, complaint_id, actor=foreign_admin),
        lambda: FinalizeWorkOrder(work.uow).execute(
            workflow_actor(org_b.organization_id), order_id, idempotency_key=key()
        ),
    ):
        with pytest.raises(NotFoundError):
            act()


def test_a_customer_never_reads_a_work_order(work: Work) -> None:
    complaint_id = work.started()

    with pytest.raises(PermissionDeniedError):
        GetWorkOrder(work.uow).execute(work.customer, work.order(complaint_id).id)


@pytest.fixture
def http(signed_in_app: FastAPI, org_a: World) -> Http:
    return Http(signed_in_app, org_a)


def test_each_role_is_refused_what_it_must_not_do(http: Http, work: Work) -> None:
    complaint_id = work.started()
    order = f"/work-orders/{work.order(complaint_id).id}"
    review = f"/reviews/{work.review(complaint_id, ApprovalType.ASSIGNMENT_REVIEW).id}"
    version = {"expected_version": 1}
    technician_only: list[tuple[str, dict[str, Any] | None, str]] = [
        ("/work-orders/assigned", None, "GET"),
        (f"{order}/start", version, "POST"),
        (f"{order}/observations", {"observation_type": "note", "description": "x"}, "POST"),
        (f"{order}/completion", version, "POST"),
        (f"{order}/blockers", {"reason": "other", "description": "x"}, "POST"),
        (f"{order}/blockers/{uuid4()}/end", None, "POST"),
    ]
    admin_only: list[tuple[str, dict[str, Any] | None, str]] = [
        (f"{order}/release", {"reason": "x", **version}, "POST"),
        (f"{order}/required-skills", None, "GET"),
        (f"{order}/required-skills", {"skills": [], **version}, "PUT"),
        (
            f"{review}/assignment-decision",
            {"decision": "reject", "comment": "x", **version},
            "POST",
        ),
        (
            f"{review}/assignment-decision",
            {"decision": "approve", "technician_id": str(work.technician_id), **version},
            "POST",
        ),
    ]
    refused = (
        [(Role.ADMIN, *one) for one in technician_only]
        + [(Role.TECHNICIAN, *one) for one in admin_only]
        + [(Role.CUSTOMER, *one) for one in (*technician_only, *admin_only, (order, None, "GET"))]
    )

    for role, path, body, method in refused:
        response = http(role, path, body, method=method)
        assert error_code(response) == (403, "PERMISSION_DENIED"), (role, method, path)


# --- HTTP ---------------------------------------------------------------------------------


def test_the_whole_work_over_http(http: Http, work: Work) -> None:
    complaint_id = work.approved()
    (pending,) = http(Role.ADMIN, "/reviews/pending?type=assignment").json()["items"]
    review = f"/reviews/{pending['review_id']}"
    details = http(Role.ADMIN, review).json()
    (candidate,) = details["technicians"]["eligible"]
    assert candidate["matched_skills"][0]["code"] == "PUMPS"
    decision = f"{review}/assignment-decision"
    body = {"decision": "approve", "expected_version": details["version"]}
    assert http(Role.ADMIN, decision, body).status_code == 422  # Which technician?
    # This endpoint is for complaints and reports.
    wrong = http(Role.ADMIN, f"{review}/decision", body)
    assert error_code(wrong) == (422, "VALIDATION_FAILED")
    chosen = http(
        Role.ADMIN, decision, {**body, "technician_id": candidate["technician_id"]}
    ).json()
    assert (chosen["decision"], chosen["complaint_status"]) == ("approve", "assigned")

    (item,) = http(Role.TECHNICIAN, "/work-orders/assigned?status=active").json()["items"]
    assert item["complaint"]["complaint_id"] == str(complaint_id)
    order = f"/work-orders/{item['work_order_id']}"
    started = http(Role.TECHNICIAN, f"{order}/start", {"expected_version": item["version"]}).json()
    assert started["status"] == "in_progress"
    measured = http(
        Role.TECHNICIAN,
        f"{order}/observations",
        {
            "observation_type": "measurement",
            "description": "Pressure",
            "value": "280.10",
            "unit": "psi",
        },
    )
    assert (measured.status_code, measured.json()["value"]) == (201, "280.10")
    report = {
        "work_performed": ["Cleaned the line."],
        "observations": ["It still leaks."],
        "outcome": "not_fixed",
        "outcome_explanation": "A part is missing.",
        "expected_version": started["version"],
    }
    submitted = http(Role.TECHNICIAN, f"{order}/completion", report).json()
    assert (submitted["status"], submitted["missing_fields"]) == ("pending_report_review", [])

    (pending,) = http(Role.ADMIN, "/reviews/pending?type=report").json()["items"]
    review = f"/reviews/{pending['review_id']}"
    details = http(Role.ADMIN, review).json()
    assert details["report"]["outcome_explanation"] == "A part is missing."
    assert [update["description"] for update in details["work_updates"]] == ["Pressure"]
    body = {"decision": "approve", "expected_version": details["version"]}
    refused = http(Role.ADMIN, f"{review}/decision", body)
    assert error_code(refused) == (409, "REPORT_NOT_FIXED")
    reject = {**body, "decision": "reject", "comment": "No."}
    assert http(Role.ADMIN, f"{review}/decision", reject).status_code == 422
    sent_back = http(
        Role.ADMIN,
        f"{review}/decision",
        {**body, "decision": "request_changes", "comment": "Use the spare part."},
    )
    assert sent_back.json()["complaint_status"] == "in_progress"
    (question,) = http(Role.TECHNICIAN, "/information-requests?status=open").json()["items"]
    assert http(Role.TECHNICIAN, order).json()["information_requests"] == [question]
    answered = http(
        Role.TECHNICIAN,
        f"/information-requests/{question['id']}/responses",
        {"answers": {"outcome": "fixed", "parts_used": "Valve"}},
    )
    assert answered.json()["complaint_status"] == "pending_report_review"

    current = http(Role.ADMIN, order).json()
    assert [(r["version"], r["outcome"]) for r in current["reports"]] == [
        (1, "not_fixed"),
        (2, "fixed"),
    ]
    late = {"reason": "Fell ill.", "expected_version": current["version"]}
    assert error_code(http(Role.ADMIN, f"{order}/release", late)) == (
        409,
        "WORK_ORDER_STATE_CONFLICT",
    )


def test_release_and_required_skills_over_http(http: Http, work: Work) -> None:
    complaint_id = work.approved()
    order = f"/work-orders/{work.order(complaint_id).id}"
    skills = http(Role.ADMIN, f"{order}/required-skills").json()
    assert [(s["code"], s["requirement"]) for s in skills["skills"]] == [("PUMPS", "required")]
    changed = http(
        Role.ADMIN,
        f"{order}/required-skills",
        {"skills": [], "expected_version": skills["version"]},
        method="PUT",
    ).json()
    assert changed["skills"] == []
    work.assign(complaint_id)
    version = http(Role.ADMIN, order).json()["version"]

    released = http(
        Role.ADMIN, f"{order}/release", {"reason": "Fell ill.", "expected_version": version}
    )

    assert released.json()["status"] == "created"
    assert error_code(http(Role.TECHNICIAN, order)) == (404, "NOT_FOUND")


def test_no_important_change_is_without_an_audit_event(work: Work) -> None:
    complaint_id = work.reported(NOT_FIXED)
    work.release(complaint_id)
    work.play()
    work.decide(RejectAssignment, complaint_id)

    with work.session_factory() as session:
        actions = set(
            session.scalars(
                select(AuditEvent.action).where(
                    AuditEvent.organization_id == work.world.organization_id
                )
            )
        )
    assert actions >= {"assignment.released", "assignment.rejected", "assignment.approved"}
