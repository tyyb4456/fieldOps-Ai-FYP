"""Plays complaints from start to end, as the people of the demo organization.

It calls the same use cases as the app, so it shows what really happens, and nothing more. It
works only in the demo organization: it repairs the demo data first, acts only as people from
it, and handles only its events. Every run adds new complaints. Old ones stay to be looked at.
"""

import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import timedelta
from types import MappingProxyType
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.application.complaints.cancel import CancelComplaint
from app.application.complaints.create import CreateComplaint, NewComplaint
from app.application.complaints.notes import AddComplaintNote
from app.application.complaints.resolution import CompleteComplaintByTimeout, ConfirmResolution
from app.application.context import ActorContext
from app.application.information_requests.ports import InformationRequestRecord
from app.application.permissions import permissions_for
from app.application.ports import UnitOfWork
from app.application.reviews.assignment_decisions import ApproveAssignment
from app.application.reviews.cancellation_decisions import ApproveCancellation
from app.application.reviews.complaint_decisions import ApproveComplaint
from app.application.reviews.decisions import DecisionInput
from app.application.reviews.read import GetReview
from app.application.reviews.report_decisions import AcceptReport
from app.application.work_orders.ports import NewWorkUpdate, WorkOrderRecord
from app.application.work_orders.technician import AddWorkUpdate, StartWork, SubmitCompletion
from app.application.workflow_runs.actor import workflow_actor
from app.commands.closing import closing_actor
from app.commands.demo import DEMO_ADMIN_EMAIL, DEMO_ORGANIZATION, seed_demo
from app.common.exceptions import ConflictError
from app.common.types import ActionSource, ActorType
from app.domain.approvals.enums import ApprovalType
from app.domain.information_requests.enums import InformationRequestStatus
from app.domain.organizations.enums import Role
from app.domain.work_orders.completion import CompletionContent
from app.domain.work_orders.enums import CompletionOutcome, WorkUpdateType
from app.infrastructure.database.models import (
    Asset,
    CustomerAccountMember,
    OrganizationMember,
    User,
)
from app.infrastructure.database.unit_of_work import SqlUnitOfWork, unit_of_work_factory
from app.infrastructure.outbox.dispatcher import EventHandler, OutboxDispatcher

CUSTOMER_EMAIL = "demo.farah@example.com"
ASSET = "DEMO-AC-1"
# Another copy of the dispatcher may be handling our events.
LONGEST_WAIT = 30.0

_FIXED = CompletionContent(
    work_performed=("Cleaned the drain line.",),
    observations=("The water runs off again.",),
    outcome=CompletionOutcome.FIXED,
)


def _key() -> str:
    return f"demo-{uuid4().hex}"


@dataclass
class _Stage:
    """One complaint, and the people who take part."""

    session_factory: sessionmaker[Session]
    organization_id: UUID
    # The workflow, in this process.
    handlers: Mapping[str, EventHandler]
    before_step: Callable[[], object] | None = None
    complaint_id: UUID | None = None
    admin: ActorContext = field(init=False)
    customer: ActorContext = field(init=False)

    def __post_init__(self) -> None:
        self.open = unit_of_work_factory(self.session_factory)
        self.system = workflow_actor(self.organization_id)
        self.dispatcher = OutboxDispatcher(
            self.session_factory, self.handlers, self.organization_id
        )
        self.admin = self._person(DEMO_ADMIN_EMAIL, Role.ADMIN)
        self.customer = self._person(CUSTOMER_EMAIL, Role.CUSTOMER)

    def _person(self, email: str, role: Role) -> ActorContext:
        with SqlUnitOfWork(self.session_factory, self.system) as uow:
            member = CustomerAccountMember if role is Role.CUSTOMER else OrganizationMember
            user_id = uow.session.scalars(
                select(User.id)
                .join(member, member.user_id == User.id)
                .where(User.email == email, member.organization_id == self.organization_id)
            ).one()
        return self._actor(user_id, role)

    def _actor(self, user_id: UUID, role: Role) -> ActorContext:
        accounts: Sequence[UUID] = ()
        if role is Role.CUSTOMER:
            with SqlUnitOfWork(self.session_factory, self.system) as uow:
                accounts = uow.session.scalars(
                    select(CustomerAccountMember.customer_account_id).where(
                        CustomerAccountMember.organization_id == self.organization_id,
                        CustomerAccountMember.user_id == user_id,
                    )
                ).all()
        return ActorContext(
            actor_type=ActorType.USER,
            organization_id=self.organization_id,
            source=ActionSource.COMMAND,
            user_id=user_id,
            roles=frozenset({role}),
            permissions=permissions_for([role]),
            account_ids=frozenset(accounts),
        )

    # --- Showing ----------------------------------------------------------------------------

    def step(self, text: str) -> None:
        if self.before_step is not None:
            self.before_step()
        print(f" - {text}")

    def show(self) -> None:
        with self.open(self.system) as uow:
            view = uow.lifecycle.view(self.known_id)
        orders = ", ".join(f"{order.reference} {order.status}" for order in view.work_orders)
        print(
            f"   {view.complaint.reference}: {view.complaint.status}  [{orders or 'no work yet'}]"
        )

    # --- Acting -----------------------------------------------------------------------------

    @property
    def known_id(self) -> UUID:
        if self.complaint_id is None:
            raise RuntimeError("the story starts with a report")
        return self.complaint_id

    def workflow(self) -> None:
        """Gives the saved events of this organization to the workflow."""
        deadline = time.monotonic() + LONGEST_WAIT
        while self.dispatcher.waiting():
            handled = self.dispatcher.run_once()
            if handled.to_retry or handled.failed or time.monotonic() > deadline:
                raise ConflictError("The workflow did not finish its step.")
            if not handled.dispatched:
                time.sleep(0.1)

    def version(self) -> int:
        with self.open(self.system) as uow:
            return uow.lifecycle.get(self.known_id).version

    def _review(self, approval_type: ApprovalType) -> DecisionInput:
        with self.open(self.admin) as uow:
            review = uow.reviews.open_one(self.known_id, approval_type)
        if review is None:
            raise ConflictError("Nothing waits for an admin. Did someone else take this step?")
        return DecisionInput(review_id=review.id, expected_version=review.version)

    def _order(self, uow: UnitOfWork) -> WorkOrderRecord:
        order = uow.work.open_for(self.known_id)
        if order is None:
            raise ConflictError("The complaint has no open work order.")
        return order

    def report(self) -> None:
        with SqlUnitOfWork(self.session_factory, self.system) as uow:
            asset_id = uow.session.scalars(
                select(Asset.id).where(
                    Asset.organization_id == self.organization_id, Asset.external_ref == ASSET
                )
            ).one()
        self.step("The customer reports a problem.")
        self.complaint_id = (
            CreateComplaint(self.open)
            .execute(
                self.customer,
                NewComplaint(
                    description="Water is leaking from the air conditioner.",
                    asset_id=asset_id,
                    # Other demo complaints may be about the same asset.
                    confirm_not_duplicate=True,
                ),
                idempotency_key=_key(),
            )
            .complaint_id
        )
        self.show()

    def note(self) -> None:
        self.step("The customer adds a note.")
        AddComplaintNote(self.open).execute(
            self.customer, self.known_id, "It is worse in the evening.", idempotency_key=_key()
        )

    def approve(self) -> None:
        self.step("An admin approves it, and the workflow creates a work order.")
        ApproveComplaint(self.open).execute(
            self.admin, self._review(ApprovalType.COMPLAINT_REVIEW), idempotency_key=_key()
        )
        self.workflow()
        self.show()

    def assign(self) -> None:
        decision = self._review(ApprovalType.ASSIGNMENT_REVIEW)
        found = GetReview(self.open).execute(self.admin, decision.review_id).technicians
        if found is None or not found.eligible:
            raise ConflictError("No demo technician is free for this job.")
        self.step(f"An admin chooses {found.eligible[0].name}.")
        for other in found.not_eligible:
            print(f"     Not possible: {other.name} ({', '.join(other.reasons)})")
        ApproveAssignment(self.open).execute(
            self.admin,
            decision,
            technician_id=found.eligible[0].technician_id,
            idempotency_key=_key(),
        )
        self.workflow()
        self.show()

    def _technician(self) -> tuple[ActorContext, WorkOrderRecord]:
        with self.open(self.system) as uow:
            order = self._order(uow)
            assignment = uow.work.open_assignment(order.id)
        if assignment is None:
            raise ConflictError("Nobody is assigned.")
        return self._actor(assignment.technician_user_id, Role.TECHNICIAN), order

    def start(self) -> None:
        self.step("The technician starts and writes down what they see.")
        technician, order = self._technician()
        StartWork(self.open).execute(
            technician, order.id, expected_version=order.version, idempotency_key=_key()
        )
        AddWorkUpdate(self.open).execute(
            technician,
            order.id,
            NewWorkUpdate(
                update_type=WorkUpdateType.OBSERVATION, description="The drain line is blocked."
            ),
            idempotency_key=_key(),
        )
        self.workflow()
        self.show()

    def finish(self) -> None:
        self.step("The technician reports that it is fixed.")
        technician, order = self._technician()
        SubmitCompletion(self.open).execute(
            technician, order.id, _FIXED, expected_version=order.version, idempotency_key=_key()
        )
        self.workflow()
        self.show()
        self.step("An admin accepts the report, and the customer is asked.")
        AcceptReport(self.open).execute(
            self.admin, self._review(ApprovalType.REPORT_REVIEW), idempotency_key=_key()
        )
        self.workflow()
        self.show()

    def work(self) -> None:
        """One whole pass, from the approval to the question "Is it fixed?"."""
        self.approve()
        self.assign()
        self.start()
        self.finish()

    def answer(self, outcome: CompletionOutcome, comment: str | None = None) -> None:
        self.step(
            "The customer says: fixed."
            if outcome is CompletionOutcome.FIXED
            else "The customer says: not fixed. It goes back to an admin."
        )
        ConfirmResolution(self.open).execute(
            self.customer,
            self.known_id,
            outcome,
            comment=comment,
            expected_version=self.version(),
            idempotency_key=_key(),
        )
        self.workflow()
        self.show()

    def stay_silent(self) -> None:
        question = self._open_question()
        if question.due_at is None:
            raise RuntimeError("this question always has a due date")
        self.step("The customer does not answer. We pretend that the days have passed.")
        CompleteComplaintByTimeout(self.open).execute(
            closing_actor(self.organization_id),
            question.id,
            now=question.due_at + timedelta(seconds=1),
        )
        self.workflow()
        self.show()

    def _open_question(self) -> InformationRequestRecord:
        with self.open(self.customer) as uow:
            found = uow.information_requests.page(
                status=InformationRequestStatus.OPEN, complaint_id=self.known_id, limit=1
            )
        if not found:
            raise ConflictError("The customer has no open question.")
        return found[0]

    def cancel(self) -> None:
        self.step("The customer wants to cancel. Work has started, so an admin is asked.")
        result = CancelComplaint(self.open).execute(
            self.customer,
            self.known_id,
            reason="We bought a new one.",
            expected_version=self.version(),
            idempotency_key=_key(),
        )
        print(f"   Result: {result.result}")
        self.show()
        self.step("An admin agrees.")
        ApproveCancellation(self.open).execute(
            self.admin, self._review(ApprovalType.CANCELLATION_REQUEST), idempotency_key=_key()
        )
        self.workflow()
        self.show()


def _fixed(stage: _Stage) -> None:
    stage.report()
    stage.note()
    stage.work()
    stage.answer(CompletionOutcome.FIXED)


def _not_fixed(stage: _Stage) -> None:
    stage.report()
    stage.work()
    stage.answer(CompletionOutcome.NOT_FIXED, "It leaks again.")
    stage.work()
    stage.stay_silent()


def _cancelled(stage: _Stage) -> None:
    stage.report()
    stage.approve()
    stage.assign()
    stage.start()
    stage.cancel()


STORIES: Mapping[str, tuple[str, Callable[[_Stage], None]]] = MappingProxyType(
    {
        "fixed": ("The customer says that it is fixed", _fixed),
        "not-fixed": ("Not fixed, a second visit, and no answer after that", _not_fixed),
        "cancelled": ("The customer asks to cancel while the work goes on", _cancelled),
    }
)


def play_stories(
    session_factory: sessionmaker[Session],
    names: Sequence[str],
    handlers: Mapping[str, EventHandler],
    *,
    before_step: Callable[[], object] | None = None,
) -> list[UUID]:
    """The complaints it created. The caller has checked that this is not production.
    ``handlers`` run the workflow (``direct_workflow_handlers``)."""
    organization_id = seed_demo(session_factory).organization_id
    print(f"{DEMO_ORGANIZATION}: {organization_id}")
    created = []
    for name in names:
        title, play = STORIES[name]
        print(f"\n{title}")
        stage = _Stage(session_factory, organization_id, handlers, before_step)
        play(stage)
        created.append(stage.known_id)
    return created
