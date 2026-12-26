"""The end of a run. There is only this one way, whoever ends it.

It can be the run itself, the person who stops it, the time limit, or somebody who finds a run
that was left alone. Whoever is first wins, and the others change nothing. The answer is made
from the saved pieces of text, so it is always what the stream has shown.
"""

from uuid import UUID

from app.application.context import ActorContext
from app.application.conversations.ports import NewMessage
from app.application.conversations.run_ports import RunDirectory, RunRecord, StartedRun
from app.application.ports import UnitOfWork, UnitOfWorkFactory
from app.common.types import ActionSource, ActorType
from app.domain.conversations.enums import MessageType, RunError, RunEventType, RunOutcome
from app.domain.conversations.runs import ERROR_MESSAGES

FOUND_AT_ONCE = 100


def end_run(
    uow: UnitOfWork,
    conversation_id: UUID,
    run_id: UUID,
    outcome: RunOutcome,
    error: RunError | None = None,
    *,
    only_if_lost: bool = False,
) -> RunRecord:
    """In the transaction of the caller. Saves the last event, the answer, and the status."""
    # Always the conversation first, so two who do this at the same time never block each other.
    uow.conversations.lock(conversation_id)
    run = uow.runs.get(conversation_id, run_id)
    if not run.active or (only_if_lost and not run.lost):
        return run
    last: tuple[RunEventType, dict[str, object]]
    if error is None:
        last = RunEventType.MESSAGE_COMPLETED, {"finish_reason": outcome.value}
    else:
        last = RunEventType.STREAM_ERROR, {"code": error.value, "message": ERROR_MESSAGES[error]}
    message_id = run.answer_message_id
    # This also locks the run: no more text can come after it.
    uow.runs.append(run_id, last[0], {"message_id": str(message_id), **last[1]})
    uow.conversations.add_message(
        conversation_id,
        NewMessage(
            id=message_id,
            type=MessageType.ASSISTANT,
            content=uow.runs.written_text(run_id),
            sources=uow.runs.named_sources(run_id),
            run_id=run_id,
            outcome=outcome,
        ),
    )
    uow.runs.finish(run_id, outcome, error)
    return uow.runs.get(conversation_id, run_id)


def _keeper(organization_id: UUID) -> ActorContext:
    """Without any permission: it only ends runs and deletes old events."""
    return ActorContext(
        actor_type=ActorType.SYSTEM, organization_id=organization_id, source=ActionSource.WORKER
    )


def give_up(
    open_unit_of_work: UnitOfWorkFactory,
    organization_id: UUID,
    run: StartedRun,
    outcome: RunOutcome,
    error: RunError,
) -> None:
    """For the process that works on the run: the time is over, or the process ends."""
    with open_unit_of_work(_keeper(organization_id)) as uow:
        end_run(uow, run.conversation_id, run.run_id, outcome, error)
        uow.commit()


class InterruptLostRuns:
    """It needs no permission because only the running processes call it.

    A run that nobody works on any more never starts again by itself. The person decides.
    """

    def __init__(self, directory: RunDirectory, open_unit_of_work: UnitOfWorkFactory) -> None:
        self._directory = directory
        self._open_unit_of_work = open_unit_of_work

    def execute(self) -> int:
        """How many there were."""
        found = self._directory.lost(limit=FOUND_AT_ONCE)
        for ref in found:
            with self._open_unit_of_work(_keeper(ref.organization_id)) as uow:
                end_run(
                    uow,
                    ref.conversation_id,
                    ref.run_id,
                    RunOutcome.INTERRUPTED,
                    RunError.ANSWER_INTERRUPTED,
                    only_if_lost=True,
                )
                uow.commit()
        return len(found)


class DeleteOldRunEvents:
    """It needs no permission because only the scheduler calls it. The messages stay."""

    def __init__(self, directory: RunDirectory, open_unit_of_work: UnitOfWorkFactory) -> None:
        self._directory = directory
        self._open_unit_of_work = open_unit_of_work

    def execute(self) -> int:
        """Of how many runs."""
        total = 0
        for organization_id in self._directory.organizations_with_old_events():
            while True:
                with self._open_unit_of_work(_keeper(organization_id)) as uow:
                    deleted = uow.runs.delete_old_events(limit=FOUND_AT_ONCE)
                    uow.commit()
                total += deleted
                if deleted < FOUND_AT_ONCE:
                    break
        return total
