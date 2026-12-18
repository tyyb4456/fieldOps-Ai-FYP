"""Small rules of the running of workflows (Phase 7, Part A), without a database."""

import random
from datetime import timedelta
from uuid import uuid4

import psycopg
import pytest
from psycopg_pool import PoolTimeout
from pydantic import ValidationError

from app.common.exceptions import (
    InvalidInputError,
    PostponedError,
    WorkflowBusyError,
    WorkflowLeaseLostError,
)
from app.config import Settings
from app.infrastructure.execution.failures import failure_key
from app.infrastructure.execution.retries import is_transient, jittered
from app.infrastructure.outbox.dispatcher import SavedEvent
from app.workers.celery_app import _reference
from app.workers.workflow import WorkflowEnvelope
from app.workflows.executor import Waiting, error_code, wait_value


def _event(**payload: object) -> SavedEvent:
    return SavedEvent(
        id=uuid4(),
        organization_id=uuid4(),
        event_type="ComplaintApproved",
        aggregate_id=uuid4(),
        payload=dict(payload),
        correlation_id="req_1",
    )


def test_the_envelope_carries_ids_and_small_values_only() -> None:
    event = _event(complaint_id="c-1", run_number=2, review_kind=None, details={"text": "x"})

    envelope = WorkflowEnvelope.of(event)
    again = WorkflowEnvelope.from_message(envelope.to_message())

    assert again == envelope
    assert dict(again.ids) == {"complaint_id": "c-1", "run_number": 2, "review_kind": None}
    assert again.event_type == "ComplaintApproved"


def test_an_envelope_of_another_version_is_refused() -> None:
    message = WorkflowEnvelope.of(_event()).to_message()
    with pytest.raises(ValueError, match="version"):
        WorkflowEnvelope.from_message({**message, "version": 99})


@pytest.mark.parametrize(
    "error",
    [
        WorkflowBusyError(),
        WorkflowLeaseLostError(),
        PostponedError(timedelta(seconds=1)),
        psycopg.OperationalError("server closed the connection"),
        PoolTimeout("no connection"),
        TimeoutError(),
        ConnectionResetError(),
    ],
)
def test_errors_that_pass_are_tried_again(error: BaseException) -> None:
    assert is_transient(error)


@pytest.mark.parametrize(
    "error", [ValueError("a bug"), InvalidInputError(), KeyError("x"), RuntimeError()]
)
def test_other_errors_are_permanent(error: BaseException) -> None:
    assert not is_transient(error)


def test_waits_are_random_but_never_longer() -> None:
    rng = random.Random(7)  # noqa: S311 - a wait, not a secret
    waits = [jittered(10, rng) for _ in range(200)]
    assert all(5 <= wait <= 10 for wait in waits)
    assert len({round(wait, 3) for wait in waits}) > 100


def test_a_failure_key_does_not_depend_on_the_order() -> None:
    assert failure_key("t", {"b": "2", "a": "1"}) == failure_key("t", {"a": "1", "b": "2"})
    assert failure_key("t", {"a": "1"}) == "t:a=1"


def test_a_failed_task_is_saved_with_ids_only() -> None:
    organization = uuid4()
    message = {
        "version": 1,
        "event_id": "e-1",
        "organization_id": str(organization),
        "event_type": "ComplaintApproved",
        "ids": {"complaint_id": "c-1"},
        "comment": "text of a person",
    }
    assert _reference((message,)) == (
        organization,
        {"event_id": "e-1", "event_type": "ComplaintApproved"},
    )
    assert _reference(()) == (None, {})


def test_an_interrupt_names_its_key_and_what_it_waits_for() -> None:
    assert wait_value("review:1", Waiting.HUMAN) == {"wake_key": "review:1", "waiting": "human"}


def test_an_error_code_never_holds_the_message() -> None:
    assert error_code(ValueError("the customer's address")) == "ValueError"
    assert error_code(WorkflowBusyError()) == "WORKFLOW_BUSY"


def test_workflow_settings_have_limits() -> None:
    settings = Settings(_env_file=None)
    assert (settings.workflow_lease_seconds, settings.workflow_step_limit) == (30, 50)
    with pytest.raises(ValidationError):
        Settings(_env_file=None, workflow_lease_seconds=1)
