"""The Celery application (ADR 0002, Doc 08 §12).

    uv run celery -A app.workers.celery_app worker
    uv run celery -A app.workers.celery_app beat

Importing it opens no connection. Each process opens its own at its first task.
"""

from collections.abc import Callable, Mapping
from functools import lru_cache
from typing import Any
from uuid import UUID

from celery import Celery, Task, signals
from celery.schedules import crontab

from app.common.exceptions import ServiceUnavailableError
from app.config import Settings, get_settings
from app.infrastructure.execution.failures import record_task_failure
from app.infrastructure.execution.retries import TRANSIENT_ERRORS
from app.infrastructure.observability.logging import configure_logging
from app.workers.jobs import (
    DEFAULT_QUEUES,
    EVENT_JOBS,
    HARD_LIMIT_S,
    REGULAR_JOBS,
    SOFT_LIMIT_S,
    Envelope,
    EventJob,
    Queue,
    RegularJob,
    Services,
)
from app.workers.workflow import WORKFLOW_TASK, WorkflowEnvelope, WorkflowRuntime
from app.workflows.executor import error_code

# A message comes back after this time if its worker died. It has to be longer than any task.
VISIBILITY_TIMEOUT_S = 900


@lru_cache
def _services() -> Services:
    return Services.build(get_settings())


@lru_cache
def _workflows() -> WorkflowRuntime:
    return WorkflowRuntime.build(get_settings(), _services().session_factory)


def _reference(args: tuple[Any, ...]) -> tuple[UUID | None, dict[str, str]]:
    """The organization and the IDs of a task's message, for ``task_failures``."""
    message = args[0] if args and isinstance(args[0], Mapping) else {}
    organization = message.get("organization_id")
    reference = {
        name: str(message[name])
        for name in ("event_id", "record_id", "event_type")
        if message.get(name) is not None
    }
    return (None if organization is None else UUID(str(organization))), reference


def build_celery(
    settings: Settings,
    services: Any = _services,
    workflows: Callable[[], WorkflowRuntime] = _workflows,
) -> Celery:
    """``services`` and ``workflows`` are called in the worker, never when the application is
    built."""
    app = Celery("fieldops", broker=settings.redis_url.get_secret_value(), set_as_current=False)
    app.conf.update(
        task_default_queue=Queue.GENERAL.value,
        # ``worker`` without ``-Q`` listens to these. Celery makes the others when a message is
        # sent to them, or when ``-Q`` names them.
        task_queues={queue.value: {} for queue in DEFAULT_QUEUES},
        task_routes={
            WORKFLOW_TASK: {"queue": Queue.WORKFLOW.value},
            **{job.name: {"queue": job.queue.value} for job in EVENT_JOBS.values()},
            **{job.name: {"queue": Queue.GENERAL.value} for job in REGULAR_JOBS},
        },
        task_serializer="json",
        accept_content=["json"],
        # Results are in the database.
        task_ignore_result=True,
        # A message is only done when its task is, so a dead worker loses nothing.
        task_acks_late=True,
        task_reject_on_worker_lost=True,
        worker_prefetch_multiplier=1,
        task_soft_time_limit=SOFT_LIMIT_S,
        task_time_limit=HARD_LIMIT_S,
        broker_transport_options={
            "visibility_timeout": VISIBILITY_TIMEOUT_S,
            # The defaults look for lost messages only about every 100 seconds.
            "unacked_restore_interval": 1,
            "unacked_restore_throttle": 10,
        },
        broker_connection_timeout=2,
        broker_connection_retry_on_startup=True,
        worker_hijack_root_logger=False,
        timezone="UTC",
        # Keeps no file. Nothing depends on when a regular job ran last.
        beat_scheduler="celery.beat:Scheduler",
        beat_schedule={
            job.name: {
                "task": job.name,
                "schedule": crontab(minute=job.minutes),
                "options": {"queue": Queue.GENERAL.value, "expires": job.expires_s},
            }
            for job in REGULAR_JOBS
        },
    )

    class RecordedTask(Task):  # type: ignore[misc]
        """A task that has given up is saved in ``task_failures`` (Doc 08 §17)."""

        def on_failure(
            self,
            exc: Exception,
            task_id: str,
            args: tuple[Any, ...],
            kwargs: dict[str, Any],
            einfo: Any,
        ) -> None:
            organization_id, reference = _reference(args)
            record_task_failure(
                services().session_factory,
                task_name=self.name,
                organization_id=organization_id,
                reference={**reference, "task_id": task_id},
                error_class=error_code(exc),
            )

    # Only the database can fail here. Clerk's failures become a new event (Doc 08 §14.2).
    repeated: dict[str, Any] = {
        # Otherwise every application in this process gets the task, with these services.
        "shared": False,
        "base": RecordedTask,
        "autoretry_for": (ServiceUnavailableError,),
        "max_retries": 5,
        "retry_backoff": 5,
        "retry_backoff_max": 60,
        "retry_jitter": True,
    }

    def add_event_task(job: EventJob) -> None:
        @app.task(name=job.name, **repeated)
        def task(message: dict[str, Any]) -> None:
            job.run(services(), Envelope.from_message(message))

    def add_regular_task(job: RegularJob) -> None:
        @app.task(name=job.name, **repeated)
        def task() -> None:
            job.run(services())

    # The checkpointer and the lease can fail in more ways than the database of the use cases.
    @app.task(name=WORKFLOW_TASK, **{**repeated, "autoretry_for": TRANSIENT_ERRORS})
    def run_workflow_event(message: dict[str, Any]) -> None:
        workflows().run(WorkflowEnvelope.from_message(message))

    for event_job in EVENT_JOBS.values():
        add_event_task(event_job)
    for regular_job in REGULAR_JOBS:
        add_regular_task(regular_job)
    return app


@signals.setup_logging.connect
def _configure_logging(**_: Any) -> None:
    """Replaces Celery's own logging, which would print the arguments of a task."""
    settings = get_settings()
    configure_logging(
        level=settings.log_level,
        env=settings.app_env.value,
        include_exception_messages=not settings.is_deployed,
    )


app = build_celery(get_settings())
