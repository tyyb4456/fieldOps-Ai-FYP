"""What must be alive on a server (ADR 0016). It is made from the lists of the workers themselves,
so a new queue or regular job is watched without anybody thinking of it."""

from app.infrastructure.background_state import Expected
from app.infrastructure.execution.recovery import SWEEP_TASK
from app.workers.jobs import REGULAR_JOBS, Queue
from app.workers.workflow import WORKFLOW_TASK


def expected_work() -> Expected:
    return Expected(
        queues=tuple(queue.value for queue in Queue),
        # One job at a time, and each can take as long as a task may.
        slow_queues=frozenset({Queue.INGESTION.value}),
        regular_jobs={job.name: job.late_after for job in REGULAR_JOBS},
        workflow_tasks=frozenset({WORKFLOW_TASK, SWEEP_TASK}),
    )
