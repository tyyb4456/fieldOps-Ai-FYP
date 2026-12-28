"""Failed tasks and events, for people to look at (Doc 08 §17, Doc 03 §4.15).

Only IDs are saved, never text of a person. One open row per failing thing: a repeat raises
its count.
"""

import logging
from collections.abc import Mapping
from uuid import UUID

from sqlalchemy import func, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, sessionmaker

from app.common.types import TaskFailureStatus
from app.infrastructure.database.models import TaskFailure
from app.infrastructure.observability.outages import Outage

logger = logging.getLogger(__name__)
_NOT_SAVED = Outage(
    logger, "task failures cannot be saved", "task failures are saved again", level=logging.ERROR
)

# What a reference may hold.
_ID_NAMES = frozenset(
    {"event_id", "event_type", "record_id", "run_id", "workflow_id", "complaint_id", "task_id"}
)


def failure_key(task_name: str, reference: Mapping[str, str]) -> str:
    return ":".join([task_name, *(f"{name}={reference[name]}" for name in sorted(reference))])


def add_task_failure(
    session: Session,
    *,
    task_name: str,
    organization_id: UUID | None,
    reference: Mapping[str, str],
    error_class: str,
) -> None:
    """In the caller's transaction."""
    unknown = set(reference) - _ID_NAMES
    if unknown:
        raise ValueError(f"a task failure holds IDs only, not {sorted(unknown)}")
    session.execute(
        insert(TaskFailure)
        .values(
            organization_id=organization_id,
            task_name=task_name,
            failure_key=failure_key(task_name, reference),
            reference=dict(reference),
            error_class=error_class,
            attempts=1,
            status=TaskFailureStatus.OPEN,
        )
        .on_conflict_do_update(
            index_elements=[TaskFailure.failure_key],
            index_where=text("status = 'open'"),
            set_={
                "attempts": TaskFailure.attempts + 1,
                "last_failed_at": func.now(),
                "error_class": error_class,
            },
        )
    )


def record_task_failure(
    session_factory: sessionmaker[Session],
    *,
    task_name: str,
    organization_id: UUID | None,
    reference: Mapping[str, str],
    error_class: str,
) -> None:
    """In a transaction of its own. Never raises: the failure is in the log anyway."""
    try:
        with session_factory.begin() as session:
            add_task_failure(
                session,
                task_name=task_name,
                organization_id=organization_id,
                reference=reference,
                error_class=error_class,
            )
    except Exception as error:
        # The database itself may be the problem.
        _NOT_SAVED.failed(error, task=task_name)
    else:
        _NOT_SAVED.worked()
