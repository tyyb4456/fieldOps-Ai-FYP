"""Scenario 8: a waiting node runs again when it wakes, and it reads the decision from the
database: a forged resume value changes nothing (Doc 06 §6.2)."""

from typing import Any
from uuid import UUID, uuid4

import pytest
from langgraph.types import Command

from app.application.reviews.complaint_decisions import RejectComplaint
from app.domain.complaints.enums import ComplaintStatus
from app.infrastructure.execution.leases import HeldLease
from app.infrastructure.execution.store import SqlWorkflowStore
from app.workers.workflow import lifecycle_definitions
from app.workflows.executor import EventKind, Outcome, WorkflowContext, WorkflowEvent
from app.workflows.lifecycle import LIFECYCLE_VERSION, review_key
from tests.integration.proof.conftest import Proof, S

pytestmark = pytest.mark.proof


def _forge(proof: Proof, run_id: UUID, value: dict[str, Any]) -> Any:
    """Resumes the graph with a value of its own, as no executor ever would."""
    work = proof.work
    graph = lifecycle_definitions(proof.factory, proof.settings)[LIFECYCLE_VERSION].build(
        work.runtime.checkpoints.saver()
    )
    run = SqlWorkflowStore(proof.factory, lease_seconds=30).run(proof.world.organization_id, run_id)
    assert run is not None
    config: Any = {"configurable": {"thread_id": str(run_id)}}
    with HeldLease(proof.factory, proof.world.organization_id, run_id, seconds=30) as held:
        context = WorkflowContext(run=run, fence=held.fence, event_id=uuid4(), correlation_id=None)
        graph.invoke(Command(resume=value), config, context=context, durability="sync")
    return graph.get_state(config)


def test_a_forged_decision_is_not_believed(proof: Proof) -> None:
    work = proof.work
    complaint_id = work.intake.create(confirm_not_duplicate=True).complaint_id
    work.play()
    run = proof.run(complaint_id)
    assert run is not None
    key = review_key(work.intake.review(complaint_id).id)

    # Nothing is decided: the node looks, and waits again for the same review.
    state = _forge(proof, run.id, {"decision": "approved"})
    assert [waiting.value["wake_key"] for waiting in state.interrupts] == [key]
    assert proof.work_orders(complaint_id) == 0

    # So does a recover event, which is how an operator wakes a waiting run.
    recover = WorkflowEvent(
        event_id=uuid4(),
        organization_id=proof.world.organization_id,
        run_id=run.id,
        kind=EventKind.RECOVER,
    )
    assert work.runtime.executor.handle(recover) is Outcome.RECOVERED
    proof.waits(complaint_id, S.WAITING_FOR_HUMAN, key)

    # The admin rejected it, but its event never came: the forged "approved" still leads to
    # the rejection, because the node reads the database.
    work.intake.decide(RejectComplaint, complaint_id, "Not ours.")
    state = _forge(proof, run.id, {"decision": "approved"})
    assert not state.next
    assert work.intake.row(complaint_id).status is ComplaintStatus.REJECTED
    assert proof.work_orders(complaint_id) == 0
