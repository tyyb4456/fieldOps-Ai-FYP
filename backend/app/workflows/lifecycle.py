"""The lifecycle graph of a complaint (Doc 06 §3, §5; ADR 0011, Phase 7 Part B).

One run is one pass of a complaint: from the admin's review to the question "Is it fixed?".
The graph only coordinates. Use cases change the business records, with the run's fence, and
the nodes read those records again before they decide where to go (``ReadLifecycleFacts``),
because a person may have changed them while the run waited.

Rules that every node follows:

- A node that waits looks in the database first, and calls ``interrupt()`` only when there is
  nothing yet (ADR 0002). After it wakes, it goes to the node that reads the result.
- A step with an effect has a key made of the run and the step, so a node that runs again does
  nothing twice.
- A complaint that is over (rejected, cancelled, completed) ends the run, wherever it is. A use
  case that refuses because the complaint was cancelled meanwhile ends it the same way.
- The keys of the waits are ``review:<id>`` for the admin's complaint and assignment reviews,
  ``info:<id>`` for the customer's answer, and ``work:<work order>`` for everything after the
  assignment: the technician's report, the missing details, the report review, and a release.

Never rename or remove a node that a run can wait in (Doc 06 §14). A breaking change gets a
new version, and the old one stays until its runs have ended.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, NotRequired, TypedDict
from uuid import UUID

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.runtime import Runtime
from langgraph.types import Command, interrupt

from app.application.context import ActorContext
from app.application.investigations.investigator import Investigator, PlainInvestigator
from app.application.investigations.steps import (
    ReadInvestigationContext,
    RecommendTechnicians,
    RecordInvestigation,
)
from app.application.ports import UnitOfWorkFactory
from app.application.work_orders.workflow import (
    CreateWorkOrder,
    FinalizeWorkOrder,
    PrepareAssignmentReview,
    RequestCompletionDetails,
)
from app.application.workflow_runs.actor import workflow_actor
from app.application.workflow_runs.facts import LifecycleFacts, ReadLifecycleFacts
from app.common.exceptions import AppError, InvalidTransitionError
from app.domain.approvals.enums import ApprovalStatus
from app.domain.information_requests.enums import InformationRequestStatus
from app.domain.work_orders.enums import WorkOrderStatus
from app.domain.workflows.enums import WorkflowExecutionStatus
from app.workflows.executor import Waiting, WorkflowContext, wait_value
from app.workflows.ports import RunInfo

LIFECYCLE_VERSION = "lifecycle-1"


class Stage(StrEnum):
    """Where a run is, for people (Doc 06 §7)."""

    COMPLAINT_REVIEW = "complaint_review"
    AWAITING_CUSTOMER_INFO = "awaiting_customer_info"
    INVESTIGATION = "investigation"
    ASSIGNMENT_REVIEW = "assignment_review"
    TECHNICIAN_WORK = "technician_work"
    COMPLETION_REVIEW = "completion_review"
    FINALIZATION = "finalization"
    ENDED = "ended"


class RunOutcome(StrEnum):
    COMPLETED = "completed"
    CANCELLED = "cancelled"


class LifecycleState(TypedDict):
    """IDs and counters only (Doc 06 §7). New fields must be optional, and nodes read them with
    ``.get()``, so that runs that wait keep working (Doc 06 §14)."""

    run_id: str
    complaint_id: str
    run_number: int
    review_id: NotRequired[str]
    work_order_id: NotRequired[str]
    assignment_review_id: NotRequired[str]
    # Part C. Runs that waited before it have neither.
    investigation_report_id: NotRequired[str]
    recommendation_id: NotRequired[str]
    # How many assignment reviews this run has prepared.
    assignment_round: NotRequired[int]
    stage: NotRequired[str]
    outcome: NotRequired[str]


class UnexpectedLifecycleStateError(AppError):
    """The records are in a state that no route covers. The run fails, so that a person looks at
    it (Doc 06 §14); it never guesses."""

    default_code = "UNEXPECTED_LIFECYCLE_STATE"


class Node(StrEnum):
    LOAD_COMPLAINT_CONTEXT = "load_complaint_context"
    VERIFY_REVIEW_REQUEST = "verify_review_request"
    AWAIT_COMPLAINT_DECISION = "await_complaint_decision"
    LOAD_COMPLAINT_DECISION = "load_complaint_decision"
    REQUEST_CUSTOMER_INFORMATION = "request_customer_information"
    CREATE_WORK_ORDER = "create_work_order"
    INVESTIGATE_COMPLAINT = "investigate_complaint"
    RECOMMEND_TECHNICIAN = "recommend_technician"
    PREPARE_ASSIGNMENT_REVIEW = "prepare_assignment_review"
    AWAIT_ASSIGNMENT_DECISION = "await_assignment_decision"
    LOAD_ASSIGNMENT_DECISION = "load_assignment_decision"
    AWAIT_WORK_COMPLETION = "await_work_completion"
    VALIDATE_COMPLETION_DETAILS = "validate_completion_details"
    REQUEST_MISSING_COMPLETION_DATA = "request_missing_completion_data"
    GENERATE_COMPLETION_REPORT = "generate_completion_report"
    AWAIT_REPORT_REVIEW = "await_report_review"
    FINALIZE_WORK_ORDER = "finalize_work_order"
    REQUEST_CUSTOMER_CONFIRMATION = "request_customer_confirmation"


def review_key(review_id: UUID | str) -> str:
    return f"review:{review_id}"


def info_key(request_id: UUID | str) -> str:
    return f"info:{request_id}"


def work_key(work_order_id: UUID | str) -> str:
    return f"work:{work_order_id}"


def _go(node: Node, **update: Any) -> Command[Any]:
    return Command(goto=node.value, update=update)


def _end(facts: LifecycleFacts) -> Command[Any]:
    outcome = RunOutcome.CANCELLED if facts.cancelled else RunOutcome.COMPLETED
    return Command(goto=END, update={"outcome": outcome.value, "stage": Stage.ENDED.value})


def _uuid(state: LifecycleState, name: str) -> UUID:
    value = state.get(name)
    if value is None:
        raise UnexpectedLifecycleStateError(details={"missing": name})
    return UUID(str(value))


@dataclass(frozen=True, slots=True)
class _Steps:
    """What the nodes call: the use cases, as the workflow, with the run's fence."""

    open_unit_of_work: UnitOfWorkFactory
    investigator: Investigator

    def facts(
        self,
        state: LifecycleState,
        context: WorkflowContext,
        *,
        review: str = "",
        work_order: bool = False,
    ) -> LifecycleFacts:
        return ReadLifecycleFacts(self.open_unit_of_work).execute(
            self.actor(context),
            UUID(state["complaint_id"]),
            review_id=_uuid(state, review) if review else None,
            work_order_id=_uuid(state, "work_order_id") if work_order else None,
        )

    @staticmethod
    def actor(context: WorkflowContext) -> ActorContext:
        return workflow_actor(context.run.organization_id, request_id=context.correlation_id)

    def act(
        self,
        state: LifecycleState,
        context: WorkflowContext,
        step: Callable[[ActorContext], UUID],
        *,
        moved_on: Node | None = None,
    ) -> UUID | Command[Any]:
        """Runs a use case. When it refuses because the records have moved on, the run ends if
        the complaint is over, goes to ``moved_on`` if there is one, and fails otherwise."""
        try:
            return step(self.actor(context))
        except InvalidTransitionError:
            facts = self.facts(state, context)
            if facts.over:
                return _end(facts)
            if moved_on is not None:
                return _go(moved_on)
            raise

    @staticmethod
    def key(state: LifecycleState, step: str) -> str:
        return f"wf-{state['run_id']}-{step}"


def _build_nodes(steps: _Steps) -> dict[Node, tuple[Callable[..., Command[Any]], tuple[str, ...]]]:
    """Each node with the nodes it may go to."""

    def load_complaint_context(
        state: LifecycleState, runtime: Runtime[WorkflowContext]
    ) -> Command[Any]:
        facts = steps.facts(state, runtime.context)
        if facts.over:
            return _end(facts)
        return _go(Node.VERIFY_REVIEW_REQUEST, stage=Stage.COMPLAINT_REVIEW.value)

    def verify_review_request(
        state: LifecycleState, runtime: Runtime[WorkflowContext]
    ) -> Command[Any]:
        # ``CreateComplaint``, a reopen, and the customer's answer each open the review.
        facts = steps.facts(state, runtime.context)
        if facts.over:
            return _end(facts)
        if facts.complaint_review is None:
            raise UnexpectedLifecycleStateError(details={"missing": "complaint_review"})
        return _go(
            Node.AWAIT_COMPLAINT_DECISION,
            review_id=str(facts.complaint_review.id),
            stage=Stage.COMPLAINT_REVIEW.value,
        )

    def await_complaint_decision(
        state: LifecycleState, runtime: Runtime[WorkflowContext]
    ) -> Command[Any]:
        facts = steps.facts(state, runtime.context, review="review_id")
        if facts.over:
            return _end(facts)
        if facts.review is not None and facts.review.status == ApprovalStatus.PENDING:
            interrupt(wait_value(review_key(facts.review.id), Waiting.HUMAN))
        return _go(Node.LOAD_COMPLAINT_DECISION)

    def load_complaint_decision(
        state: LifecycleState, runtime: Runtime[WorkflowContext]
    ) -> Command[Any]:
        facts = steps.facts(state, runtime.context, review="review_id")
        if facts.over:
            # Also a rejection: the complaint is rejected, or back to completed after a reopen.
            return _end(facts)
        status = None if facts.review is None else facts.review.status
        if status == ApprovalStatus.APPROVED:
            return _go(Node.CREATE_WORK_ORDER)
        if status == ApprovalStatus.CHANGES_REQUESTED:
            return _go(Node.REQUEST_CUSTOMER_INFORMATION, stage=Stage.AWAITING_CUSTOMER_INFO.value)
        if status == ApprovalStatus.PENDING:
            return _go(Node.AWAIT_COMPLAINT_DECISION)
        latest = facts.complaint_review
        if latest is not None and str(latest.id) != state.get("review_id"):
            # A newer version of the review exists.
            return _go(Node.VERIFY_REVIEW_REQUEST)
        raise UnexpectedLifecycleStateError(details={"review_status": status})

    def request_customer_information(
        state: LifecycleState, runtime: Runtime[WorkflowContext]
    ) -> Command[Any]:
        # The admin's decision asked the question (Doc 06 §6.4). This node only waits for it.
        facts = steps.facts(state, runtime.context, review="review_id")
        if facts.over:
            return _end(facts)
        if facts.question is None:
            raise UnexpectedLifecycleStateError(details={"missing": "question"})
        if facts.question.status == InformationRequestStatus.OPEN:
            interrupt(wait_value(info_key(facts.question.id), Waiting.EXTERNAL))
        # Answered or cancelled: either opens the review again, as a new version.
        return _go(Node.VERIFY_REVIEW_REQUEST)

    def create_work_order(state: LifecycleState, runtime: Runtime[WorkflowContext]) -> Command[Any]:
        context = runtime.context
        done = steps.act(
            state,
            context,
            lambda actor: CreateWorkOrder(steps.open_unit_of_work).execute(
                actor,
                UUID(state["complaint_id"]),
                idempotency_key=steps.key(state, "work-order"),
                fence=context.fence,
            ),
        )
        if isinstance(done, Command):
            return done
        return _go(
            Node.INVESTIGATE_COMPLAINT, work_order_id=str(done), stage=Stage.INVESTIGATION.value
        )

    def investigate_complaint(
        state: LifecycleState, runtime: Runtime[WorkflowContext]
    ) -> Command[Any]:
        # One investigation for each work order. A rejection or a release goes back only to
        # the recommendation; a reopen has a new work order (ADR 0011).
        context = runtime.context
        facts = steps.facts(state, context)
        if facts.over:
            return _end(facts)
        work_order_id = _uuid(state, "work_order_id")
        known, existing = ReadInvestigationContext(steps.open_unit_of_work).execute(
            steps.actor(context), work_order_id
        )
        if existing is not None:
            return _go(Node.RECOMMEND_TECHNICIAN, investigation_report_id=str(existing.id))
        # Outside of any transaction: a model may take a while. A retry asks again.
        outcome = steps.investigator.investigate(known)
        done = steps.act(
            state,
            context,
            lambda actor: RecordInvestigation(steps.open_unit_of_work).execute(
                actor,
                work_order_id,
                outcome,
                run_id=UUID(state["run_id"]),
                idempotency_key=steps.key(state, f"investigation-{work_order_id}"),
                fence=context.fence,
            ),
        )
        if isinstance(done, Command):
            return done
        return _go(
            Node.RECOMMEND_TECHNICIAN,
            investigation_report_id=str(done),
            stage=Stage.INVESTIGATION.value,
        )

    def recommend_technician(
        state: LifecycleState, runtime: Runtime[WorkflowContext]
    ) -> Command[Any]:
        # Ranks those whom the backend finds eligible; no model takes part (ADR 0011).
        context = runtime.context
        round_ = state.get("assignment_round", 0) + 1
        report = state.get("investigation_report_id")
        done = steps.act(
            state,
            context,
            lambda actor: RecommendTechnicians(steps.open_unit_of_work).execute(
                actor,
                _uuid(state, "work_order_id"),
                investigation_report_id=None if report is None else UUID(report),
                idempotency_key=steps.key(state, f"recommendation-{round_}"),
                fence=context.fence,
            ),
        )
        if isinstance(done, Command):
            return done
        return _go(
            Node.PREPARE_ASSIGNMENT_REVIEW,
            recommendation_id=str(done),
            stage=Stage.INVESTIGATION.value,
        )

    def prepare_assignment_review(
        state: LifecycleState, runtime: Runtime[WorkflowContext]
    ) -> Command[Any]:
        context = runtime.context
        round_ = state.get("assignment_round", 0) + 1
        recommendation = state.get("recommendation_id")
        done = steps.act(
            state,
            context,
            lambda actor: PrepareAssignmentReview(steps.open_unit_of_work).execute(
                actor,
                UUID(state["complaint_id"]),
                idempotency_key=steps.key(state, f"assignment-{round_}"),
                fence=context.fence,
                recommendation_id=None if recommendation is None else UUID(recommendation),
            ),
        )
        if isinstance(done, Command):
            return done
        return _go(
            Node.AWAIT_ASSIGNMENT_DECISION,
            assignment_review_id=str(done),
            assignment_round=round_,
            stage=Stage.ASSIGNMENT_REVIEW.value,
        )

    def await_assignment_decision(
        state: LifecycleState, runtime: Runtime[WorkflowContext]
    ) -> Command[Any]:
        facts = steps.facts(state, runtime.context, review="assignment_review_id")
        if facts.over:
            return _end(facts)
        if facts.review is not None and facts.review.status == ApprovalStatus.PENDING:
            interrupt(wait_value(review_key(facts.review.id), Waiting.HUMAN))
        return _go(Node.LOAD_ASSIGNMENT_DECISION)

    def load_assignment_decision(
        state: LifecycleState, runtime: Runtime[WorkflowContext]
    ) -> Command[Any]:
        facts = steps.facts(state, runtime.context, review="assignment_review_id")
        if facts.over:
            return _end(facts)
        status = None if facts.review is None else facts.review.status
        if status == ApprovalStatus.APPROVED:
            return _go(Node.AWAIT_WORK_COMPLETION, stage=Stage.TECHNICIAN_WORK.value)
        if status == ApprovalStatus.REJECTED:
            # "None of these": a new recommendation and a new review. After 3 rejections the
            # review asks for a manual selection, and offers no rejection (ADR 0011).
            return _go(Node.RECOMMEND_TECHNICIAN, stage=Stage.INVESTIGATION.value)
        if status == ApprovalStatus.PENDING:
            return _go(Node.AWAIT_ASSIGNMENT_DECISION)
        raise UnexpectedLifecycleStateError(details={"review_status": status})

    def await_work_completion(
        state: LifecycleState, runtime: Runtime[WorkflowContext]
    ) -> Command[Any]:
        facts = steps.facts(state, runtime.context, work_order=True)
        if facts.over:
            return _end(facts)
        status = None if facts.work_order is None else facts.work_order.status
        if status == WorkOrderStatus.CREATED:
            # An admin released the technician (ADR 0006): somebody else is needed.
            return _go(Node.RECOMMEND_TECHNICIAN, stage=Stage.INVESTIGATION.value)
        if status in (WorkOrderStatus.ASSIGNED, WorkOrderStatus.IN_PROGRESS):
            interrupt(wait_value(work_key(state["work_order_id"]), Waiting.EXTERNAL))
            return _go(Node.AWAIT_WORK_COMPLETION, stage=Stage.TECHNICIAN_WORK.value)
        if status in (
            WorkOrderStatus.AWAITING_COMPLETION_DETAILS,
            WorkOrderStatus.PENDING_REPORT_REVIEW,
        ):
            return _go(Node.VALIDATE_COMPLETION_DETAILS, stage=Stage.COMPLETION_REVIEW.value)
        if status == WorkOrderStatus.COMPLETED:
            # Finalized before a crash: the step gives back what it did.
            return _go(Node.FINALIZE_WORK_ORDER)
        raise UnexpectedLifecycleStateError(details={"work_order_status": status})

    def validate_completion_details(
        state: LifecycleState, runtime: Runtime[WorkflowContext]
    ) -> Command[Any]:
        # ``SubmitCompletion`` checked the report already. This node only routes on the result.
        facts = steps.facts(state, runtime.context, work_order=True)
        if facts.over:
            return _end(facts)
        if facts.report is None:
            return _go(Node.AWAIT_WORK_COMPLETION, stage=Stage.TECHNICIAN_WORK.value)
        if facts.report.complete:
            return _go(Node.GENERATE_COMPLETION_REPORT)
        return _go(Node.REQUEST_MISSING_COMPLETION_DATA)

    def request_missing_completion_data(
        state: LifecycleState, runtime: Runtime[WorkflowContext]
    ) -> Command[Any]:
        context = runtime.context
        facts = steps.facts(state, context, work_order=True)
        if facts.over:
            return _end(facts)
        report = facts.report
        if (
            facts.work_order is None
            or facts.work_order.status != WorkOrderStatus.AWAITING_COMPLETION_DETAILS
            or report is None
            or report.complete
        ):
            return _go(Node.AWAIT_WORK_COMPLETION)
        done = steps.act(
            state,
            context,
            lambda actor: RequestCompletionDetails(steps.open_unit_of_work).execute(
                actor,
                report.id,
                idempotency_key=steps.key(state, f"details-{report.id}"),
                fence=context.fence,
            ),
            moved_on=Node.AWAIT_WORK_COMPLETION,
        )
        if isinstance(done, Command):
            return done
        # The technician may have answered already.
        after = steps.facts(state, context, work_order=True)
        if (
            after.work_order is not None
            and after.work_order.status == WorkOrderStatus.AWAITING_COMPLETION_DETAILS
        ):
            interrupt(wait_value(work_key(state["work_order_id"]), Waiting.EXTERNAL))
        return _go(Node.AWAIT_WORK_COMPLETION)

    def generate_completion_report(
        state: LifecycleState, runtime: Runtime[WorkflowContext]
    ) -> Command[Any]:
        # The admin reviews the technician's report. Accepting it saves the one for the customer
        # (ADR 0015, decision 29).
        return _go(Node.AWAIT_REPORT_REVIEW, stage=Stage.COMPLETION_REVIEW.value)

    def await_report_review(
        state: LifecycleState, runtime: Runtime[WorkflowContext]
    ) -> Command[Any]:
        facts = steps.facts(state, runtime.context, work_order=True)
        if facts.over:
            return _end(facts)
        review = None if facts.report is None else facts.report.review
        if review is not None and review.status == ApprovalStatus.APPROVED:
            return _go(Node.FINALIZE_WORK_ORDER)
        status = None if facts.work_order is None else facts.work_order.status
        if status != WorkOrderStatus.PENDING_REPORT_REVIEW or review is None:
            # Changes were asked for, or the technician was released.
            return _go(Node.AWAIT_WORK_COMPLETION, stage=Stage.TECHNICIAN_WORK.value)
        if review.status == ApprovalStatus.PENDING:
            interrupt(wait_value(work_key(state["work_order_id"]), Waiting.HUMAN))
            return _go(Node.AWAIT_REPORT_REVIEW)
        return _go(Node.AWAIT_WORK_COMPLETION, stage=Stage.TECHNICIAN_WORK.value)

    def finalize_work_order(
        state: LifecycleState, runtime: Runtime[WorkflowContext]
    ) -> Command[Any]:
        context = runtime.context
        work_order_id = _uuid(state, "work_order_id")
        done = steps.act(
            state,
            context,
            lambda actor: FinalizeWorkOrder(steps.open_unit_of_work).execute(
                actor,
                work_order_id,
                idempotency_key=steps.key(state, f"finalize-{work_order_id}"),
                fence=context.fence,
            ),
            moved_on=Node.AWAIT_WORK_COMPLETION,
        )
        if isinstance(done, Command):
            return done
        return _go(Node.REQUEST_CUSTOMER_CONFIRMATION, stage=Stage.FINALIZATION.value)

    def request_customer_confirmation(
        state: LifecycleState, runtime: Runtime[WorkflowContext]
    ) -> Command[Any]:
        # ``FinalizeWorkOrder`` asked "Is it fixed?". The run does not wait for the answer: a
        # confirmation, the automatic close, and a reopen are use cases (Doc 06 §5.4).
        return Command(
            goto=END,
            update={"outcome": RunOutcome.COMPLETED.value, "stage": Stage.ENDED.value},
        )

    n = Node
    return {
        n.LOAD_COMPLAINT_CONTEXT: (load_complaint_context, (n.VERIFY_REVIEW_REQUEST, END)),
        n.VERIFY_REVIEW_REQUEST: (verify_review_request, (n.AWAIT_COMPLAINT_DECISION, END)),
        n.AWAIT_COMPLAINT_DECISION: (
            await_complaint_decision,
            (n.LOAD_COMPLAINT_DECISION, END),
        ),
        n.LOAD_COMPLAINT_DECISION: (
            load_complaint_decision,
            (
                n.CREATE_WORK_ORDER,
                n.REQUEST_CUSTOMER_INFORMATION,
                n.AWAIT_COMPLAINT_DECISION,
                n.VERIFY_REVIEW_REQUEST,
                END,
            ),
        ),
        n.REQUEST_CUSTOMER_INFORMATION: (
            request_customer_information,
            (n.VERIFY_REVIEW_REQUEST, END),
        ),
        n.CREATE_WORK_ORDER: (create_work_order, (n.INVESTIGATE_COMPLAINT, END)),
        n.INVESTIGATE_COMPLAINT: (investigate_complaint, (n.RECOMMEND_TECHNICIAN, END)),
        n.RECOMMEND_TECHNICIAN: (recommend_technician, (n.PREPARE_ASSIGNMENT_REVIEW, END)),
        n.PREPARE_ASSIGNMENT_REVIEW: (
            prepare_assignment_review,
            (n.AWAIT_ASSIGNMENT_DECISION, END),
        ),
        n.AWAIT_ASSIGNMENT_DECISION: (
            await_assignment_decision,
            (n.LOAD_ASSIGNMENT_DECISION, END),
        ),
        n.LOAD_ASSIGNMENT_DECISION: (
            load_assignment_decision,
            (n.AWAIT_WORK_COMPLETION, n.RECOMMEND_TECHNICIAN, n.AWAIT_ASSIGNMENT_DECISION, END),
        ),
        n.AWAIT_WORK_COMPLETION: (
            await_work_completion,
            (
                n.RECOMMEND_TECHNICIAN,
                n.AWAIT_WORK_COMPLETION,
                n.VALIDATE_COMPLETION_DETAILS,
                n.FINALIZE_WORK_ORDER,
                END,
            ),
        ),
        n.VALIDATE_COMPLETION_DETAILS: (
            validate_completion_details,
            (
                n.AWAIT_WORK_COMPLETION,
                n.GENERATE_COMPLETION_REPORT,
                n.REQUEST_MISSING_COMPLETION_DATA,
                END,
            ),
        ),
        n.REQUEST_MISSING_COMPLETION_DATA: (
            request_missing_completion_data,
            (n.AWAIT_WORK_COMPLETION, END),
        ),
        n.GENERATE_COMPLETION_REPORT: (generate_completion_report, (n.AWAIT_REPORT_REVIEW,)),
        n.AWAIT_REPORT_REVIEW: (
            await_report_review,
            (n.FINALIZE_WORK_ORDER, n.AWAIT_WORK_COMPLETION, n.AWAIT_REPORT_REVIEW, END),
        ),
        n.FINALIZE_WORK_ORDER: (
            finalize_work_order,
            (n.REQUEST_CUSTOMER_CONFIRMATION, n.AWAIT_WORK_COMPLETION, END),
        ),
        n.REQUEST_CUSTOMER_CONFIRMATION: (request_customer_confirmation, (END,)),
    }


@dataclass(frozen=True, slots=True)
class LifecycleGraph:
    """Implements ``WorkflowDefinition`` for ``lifecycle-1``."""

    open_unit_of_work: UnitOfWorkFactory
    investigator: Investigator = field(default_factory=PlainInvestigator)
    version: str = LIFECYCLE_VERSION

    def build(
        self, checkpointer: BaseCheckpointSaver[Any]
    ) -> CompiledStateGraph[Any, WorkflowContext, Any, Any]:
        graph = StateGraph(LifecycleState, context_schema=WorkflowContext)
        steps = _Steps(self.open_unit_of_work, self.investigator)
        for node, (action, goes_to) in _build_nodes(steps).items():
            graph.add_node(node.value, action, destinations=tuple(str(d) for d in goes_to))
        graph.add_edge(START, Node.LOAD_COMPLAINT_CONTEXT.value)
        return graph.compile(checkpointer=checkpointer)

    def first_input(self, run: RunInfo) -> dict[str, Any]:
        return {
            "run_id": str(run.id),
            "complaint_id": str(run.complaint_id),
            "run_number": run.run_number,
            "stage": Stage.COMPLAINT_REVIEW.value,
        }

    def stage(self, values: Mapping[str, Any]) -> str | None:
        stage = values.get("stage")
        return None if stage is None else str(stage)

    def final_status(self, values: Mapping[str, Any]) -> WorkflowExecutionStatus:
        if values.get("outcome") == RunOutcome.CANCELLED:
            return WorkflowExecutionStatus.CANCELLED
        return WorkflowExecutionStatus.COMPLETED
