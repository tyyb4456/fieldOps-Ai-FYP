"""The Celery application (ADR 0002, Doc 08 §12).

    uv run celery -A app.workers.celery_app worker
    uv run celery -A app.workers.celery_app beat

Importing it opens no connection. Each process opens its own at its first task.
"""

import logging
import time
from collections.abc import Callable, Mapping
from functools import lru_cache
from typing import Any
from uuid import UUID

from celery import Celery, Task, signals
from celery.exceptions import Retry
from celery.schedules import crontab

from app.common.exceptions import ServiceUnavailableError
from app.config import Settings, get_settings
from app.infrastructure.execution.failures import record_task_failure
from app.infrastructure.execution.retries import TRANSIENT_ERRORS
from app.infrastructure.execution.signs import SCANNER, Signs, queue_sign
from app.infrastructure.observability.context import log_fields
from app.infrastructure.observability.logging import configure_logging, log_crashes
from app.infrastructure.observability.outages import Outage
from app.infrastructure.scanners import signature_age
from app.workers.connection import KeepsGoingAmqp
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
    sign_task,
)
from app.workers.workflow import WORKFLOW_TASK, WorkflowEnvelope, WorkflowRuntime
from app.workflows.executor import error_code

# A message comes back after this time if its worker died. It has to be longer than any task.
VISIBILITY_TIMEOUT_S = 900

logger = logging.getLogger(__name__)
_REGULAR = Outage(logger, "a regular job did not work", "the regular jobs work again")


@lru_cache
def _services() -> Services:
    return Services.build(get_settings())


@lru_cache
def _workflows() -> WorkflowRuntime:
    return WorkflowRuntime.build(get_settings(), _services().session_factory)


def _message(args: tuple[Any, ...]) -> Mapping[str, Any]:
    return args[0] if args and isinstance(args[0], Mapping) else {}


def _ids(args: tuple[Any, ...]) -> dict[str, Any]:
    """What every log line of the task gets. A task without a message has nothing of it."""
    message = _message(args)
    found = {
        name: message.get(name)
        for name in ("event_id", "event_type", "organization_id", "record_id")
    }
    found["complaint_id"] = (message.get("ids") or {}).get("complaint_id")
    # Of the request that this work goes back to.
    found["request_id"] = message.get("correlation_id")
    return found


def _reference(args: tuple[Any, ...]) -> tuple[UUID | None, dict[str, str]]:
    """The organization and the IDs of a task's message, for ``task_failures``."""
    message = _message(args)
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
    app = Celery(
        "fieldops",
        broker=settings.redis_url.get_secret_value(),
        set_as_current=False,
        amqp=KeepsGoingAmqp,
    )
    app.conf.update(
        task_default_queue=Queue.GENERAL.value,
        # ``worker`` without ``-Q`` listens to these. Celery makes the others when a message is
        # sent to them, or when ``-Q`` names them.
        task_queues={queue.value: {} for queue in DEFAULT_QUEUES},
        task_routes={
            WORKFLOW_TASK: {"queue": Queue.WORKFLOW.value},
            **{job.name: {"queue": job.queue.value} for job in EVENT_JOBS.values()},
            **{job.name: {"queue": Queue.GENERAL.value} for job in REGULAR_JOBS},
            **{sign_task(queue): {"queue": queue.value} for queue in Queue},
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
        # For ever. With the normal 100 tries, workers and beat end after 46 minutes without Redis,
        # and do not come back with it.
        broker_connection_max_retries=None,
        broker_connection_retry_on_startup=True,
        worker_hijack_root_logger=False,
        timezone="UTC",
        # Keeps no file. Nothing depends on when a regular job ran last.
        beat_scheduler="app.workers.beat:SigningScheduler",
        beat_schedule={
            **{
                sign_task(queue): {
                    "task": sign_task(queue),
                    "schedule": crontab(),
                    # The next one comes in a minute.
                    "options": {"queue": queue.value, "expires": 50},
                }
                for queue in Queue
            },
            **{
                job.name: {
                    "task": job.name,
                    "schedule": crontab(minute=job.minutes),
                    "options": {"queue": Queue.GENERAL.value, "expires": job.expires_s},
                }
                for job in REGULAR_JOBS
            },
        },
    )

    @lru_cache(maxsize=1)
    def signs() -> Signs:
        return Signs(services().session_factory)

    class RecordedTask(Task):  # type: ignore[misc]
        """Its log lines have the IDs of its message, it is a sign of life of its queue, and when
        it has given up, that is saved in ``task_failures`` (Doc 08 §17).

        Celery's own lines are off: they hold the text of an error."""

        served: Queue = Queue.GENERAL
        # Runs again soon by itself, so its lines would only be many.
        is_regular = False
        # Needs no database, so its success does not mean that the regular jobs work.
        is_sign = False

        def __call__(self, *args: Any, **kwargs: Any) -> Any:
            attempt = self.request.retries + 1
            with log_fields(**_ids(args), task=self.name, task_id=self.request.id, attempt=attempt):
                signs().give(queue_sign(self.served))
                started = time.perf_counter()
                if not self.is_regular:
                    logger.info("task started")
                try:
                    result = self.run(*args, **kwargs)
                except Retry as again:
                    if self.is_regular:
                        _REGULAR.failed(again.exc or again, task=self.name)
                    else:
                        error = type(again.exc or again).__name__
                        logger.warning("task will be tried again", extra={"error_type": error})
                    raise
                finally:
                    # Also after a long one, which was a sign of life all the time.
                    signs().give(queue_sign(self.served))
                if self.is_regular:
                    if not self.is_sign:
                        _REGULAR.worked()
                else:
                    took = round((time.perf_counter() - started) * 1000, 1)
                    logger.info("task finished", extra={"duration_ms": took})
                return result

        def on_failure(
            self,
            exc: Exception,
            task_id: str,
            args: tuple[Any, ...],
            kwargs: dict[str, Any],
            einfo: Any,
        ) -> None:
            organization_id, reference = _reference(args)
            with log_fields(**_ids(args), task=self.name, task_id=task_id):
                if self.is_regular and isinstance(exc, TRANSIENT_ERRORS):
                    _REGULAR.failed(exc, task=self.name)
                else:
                    logger.error("task failed", exc_info=exc)
            if self.is_sign:
                return  # The next one comes in a minute, and nothing was left undone.
            record_task_failure(
                services().session_factory,
                task_name=self.name,
                organization_id=organization_id,
                # A regular job has one row, however often it fails. Its next good run closes it.
                reference={**reference, "task_id": task_id} if reference else {},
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
        @app.task(name=job.name, served=job.queue, **repeated)
        def task(message: dict[str, Any]) -> None:
            job.run(services(), Envelope.from_message(message))

    def add_regular_task(job: RegularJob) -> None:
        @app.task(name=job.name, is_regular=True, **repeated)
        def task() -> None:
            job.run(services())
            signs().good_run(job.name)

    def add_sign_task(queue: Queue) -> None:
        """Does nothing: that it runs is the sign (``RecordedTask``). Who looks for viruses is
        asked too, by the only worker that can reach the scanner."""

        @app.task(name=sign_task(queue), served=queue, is_regular=True, is_sign=True, **repeated)
        def task() -> None:
            if queue is Queue.INGESTION:
                age = signature_age(services().scanner)
                if age is not None:
                    signs().give(SCANNER, value=age.days)

    # The checkpointer and the lease can fail in more ways than the database of the use cases.
    @app.task(
        name=WORKFLOW_TASK,
        served=Queue.WORKFLOW,
        **{**repeated, "autoretry_for": TRANSIENT_ERRORS},
    )
    def run_workflow_event(message: dict[str, Any]) -> None:
        workflows().run(WorkflowEnvelope.from_message(message))

    for event_job in EVENT_JOBS.values():
        add_event_task(event_job)
    for regular_job in REGULAR_JOBS:
        add_regular_task(regular_job)
    for queue in Queue:
        add_sign_task(queue)
    return app


@signals.setup_logging.connect
def _configure_logging(**_: Any) -> None:
    """Replaces Celery's own logging."""
    settings = get_settings()
    log_crashes()
    configure_logging(
        level=settings.log_level,
        env=settings.app_env.value,
        include_exception_messages=settings.logs_error_texts,
    )


app = build_celery(get_settings())
