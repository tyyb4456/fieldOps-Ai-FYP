"""``python -m app.commands workflows ...``: runs that stalled, and failed tasks (Doc 06 §15).

    workflows status
    workflows stalled
    workflows recover <run id> --reason "..."
    workflows retry-event <event id> --reason "..."
    workflows dismiss-failure <failure id> --reason "..."

They print IDs, statuses, and codes only. What changes something is audited with the reason.
"""

import argparse
import logging
import sys
from uuid import UUID

from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings
from app.infrastructure.execution.operations import (
    RefusedError,
    dismiss_failure,
    open_failures,
    overview,
    recover_run,
    retry_event,
    stalled_runs,
)

logger = logging.getLogger(__name__)


def add_parser(commands: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:
    workflows = commands.add_parser(
        "workflows", help="look at workflow runs and failed tasks, and send stalled runs on"
    )
    actions = workflows.add_subparsers(dest="action", required=True)
    actions.add_parser("status", help="runs by status, the oldest waits, stalled runs, failures")
    actions.add_parser("stalled", help="stalled and failed runs, and open task failures")

    recover = actions.add_parser(
        "recover",
        help="send a stalled, failed, or waiting run on from its checkpoint (audited)",
    )
    recover.add_argument("run_id", type=UUID)
    recover.add_argument("--reason", required=True, help="why; saved in the audit log")

    retry = actions.add_parser(
        "retry-event",
        help="let the dispatcher send an event again that failed or whose task gave up (audited)",
    )
    retry.add_argument("event_id", type=UUID)
    retry.add_argument("--reason", required=True, help="why; saved in the audit log")

    dismiss = actions.add_parser(
        "dismiss-failure", help="mark a task failure as ignored: nobody will retry it (audited)"
    )
    dismiss.add_argument("failure_id", type=UUID)
    dismiss.add_argument("--reason", required=True, help="why; saved in the audit log")


def _time(value: object) -> str:
    return f"{value:%Y-%m-%d %H:%M:%S}" if value is not None else "-"


def _status(session_factory: sessionmaker[Session], settings: Settings) -> int:
    seen = overview(
        session_factory,
        stall_seconds=settings.workflow_stall_seconds,
        retention_days=settings.checkpoint_retention_days,
    )
    print("Workflow runs by status:")
    if not seen.by_status:
        print("  none")
    for status, count in sorted(seen.by_status.items()):
        since = seen.oldest_wait.get(status)
        oldest = f"  (oldest unchanged since {_time(since)} UTC)" if since is not None else ""
        print(f"  {status:<28}{count:>6}{oldest}")
    print(f"Stalled now: {seen.stalled}")
    print(f"Open task failures: {seen.open_failures}")
    print(f"Runs whose checkpoints are due for deletion: {seen.checkpoints_due}")
    return 0


def _stalled(session_factory: sessionmaker[Session], settings: Settings) -> int:
    runs = stalled_runs(session_factory, stall_seconds=settings.workflow_stall_seconds)
    print(f"Stalled or failed runs: {len(runs)}")
    for run in runs:
        print(
            f"  run {run.id}  {run.status}  stage={run.stage or '-'}"
            f"  waiting_for={run.waiting_for or '-'}  tries={run.recover_count}"
            f"  error={run.error_code or '-'}  changed={_time(run.updated_at)}"
            f"  complaint={run.complaint_id} pass={run.run_number}"
            f"  organization={run.organization_id}"
        )
    failures = open_failures(session_factory)
    print(f"Open task failures: {len(failures)}")
    for failure in failures:
        reference = " ".join(f"{name}={value}" for name, value in sorted(failure.reference.items()))
        print(
            f"  failure {failure.id}  {failure.task_name}  {failure.error_class}"
            f"  attempts={failure.attempts}  last={_time(failure.last_failed_at)}  {reference}"
        )
    return 0


def run_workflows(
    options: argparse.Namespace, session_factory: sessionmaker[Session], settings: Settings
) -> int:
    """Returns the exit code."""
    if options.action == "status":
        return _status(session_factory, settings)
    if options.action == "stalled":
        return _stalled(session_factory, settings)
    try:
        if options.action == "recover":
            recovered = recover_run(session_factory, options.run_id, options.reason)
            print(
                f"Run {options.run_id} ({recovered.from_status}) will be sent on by event"
                f" {recovered.event_id}. Task failures resolved: {recovered.failures_resolved}."
            )
        elif options.action == "retry-event":
            retried = retry_event(session_factory, options.event_id, options.reason)
            print(
                f"Event {options.event_id} ({retried.event_type}, {retried.from_status}) waits"
                f" for the dispatcher again. Task failures resolved: {retried.failures_resolved}."
            )
        else:
            organization_id = dismiss_failure(session_factory, options.failure_id, options.reason)
            if organization_id is None:
                # No organization, so no audit event: the log keeps it.
                logger.warning(
                    "task failure dismissed",
                    extra={"failure_id": str(options.failure_id), "reason": options.reason},
                )
            print(f"Task failure {options.failure_id} is ignored now.")
    except RefusedError as error:
        print(f"{error} Nothing was changed.", file=sys.stderr)
        return 1
    return 0
