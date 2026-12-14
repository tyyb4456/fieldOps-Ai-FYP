"""The Celery application (ADR 0002, Doc 08 §12).

    uv run celery -A app.workers.celery_app worker
    uv run celery -A app.workers.celery_app beat

Importing it opens no connection. Each process opens its own at its first task.
"""

from functools import lru_cache
from typing import Any

from celery import Celery, signals
from celery.schedules import crontab

from app.common.exceptions import ServiceUnavailableError
from app.config import Settings, get_settings
from app.infrastructure.observability.logging import configure_logging
from app.workers.jobs import (
    EVENT_JOBS,
    REGULAR_JOBS,
    Envelope,
    EventJob,
    Queue,
    RegularJob,
    Services,
)

SOFT_LIMIT_S = 540
HARD_LIMIT_S = 600
# A message comes back after this time if its worker died. It has to be longer than any task.
VISIBILITY_TIMEOUT_S = 900


@lru_cache
def _services() -> Services:
    return Services.build(get_settings())


def build_celery(settings: Settings, services: Any = _services) -> Celery:
    """``services`` is called in the worker, never when the application is built."""
    app = Celery("fieldops", broker=settings.redis_url, set_as_current=False)
    app.conf.update(
        task_default_queue=Queue.GENERAL.value,
        # ``worker`` without ``-Q`` listens to both.
        task_queues={queue.value: {} for queue in Queue},
        task_routes={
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

    # Only the database can fail here. Clerk's failures become a new event (Doc 08 §14.2).
    repeated: dict[str, Any] = {
        # Otherwise every application in this process gets the task, with these services.
        "shared": False,
        "autoretry_for": (ServiceUnavailableError,),
        "max_retries": 5,
        "retry_backoff": 5,
        "retry_backoff_max": 60,
    }

    def add_event_task(job: EventJob) -> None:
        @app.task(name=job.name, **repeated)
        def task(message: dict[str, Any]) -> None:
            job.run(services(), Envelope.from_message(message))

    def add_regular_task(job: RegularJob) -> None:
        @app.task(name=job.name, **repeated)
        def task() -> None:
            job.run(services())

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
