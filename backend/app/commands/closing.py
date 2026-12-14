"""``close-unconfirmed``: ends complaints whose customer did not answer in time (Doc 08 §14.3).

It looks through all organizations, and closes each complaint in its own transaction as a
system actor of that organization. It can run at any time, also twice at once. A worker does the
same every hour (``app.workers.jobs``).
"""

import logging
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select, tuple_
from sqlalchemy.orm import Session, sessionmaker

from app.application.complaints.resolution import CompleteComplaintByTimeout
from app.application.context import ActorContext
from app.application.permissions import AUTO_CLOSE_PERMISSIONS
from app.common.exceptions import AppError
from app.common.types import ActionSource, ActorType
from app.domain.information_requests.enums import (
    InformationRequestKind,
    InformationRequestStatus,
)
from app.infrastructure.database.models import InformationRequest
from app.infrastructure.database.unit_of_work import unit_of_work_factory

logger = logging.getLogger(__name__)

BATCH = 100


@dataclass(slots=True)
class CloseCounts:
    closed: int = 0
    # Somebody answered, or another copy was faster.
    skipped: int = 0
    failed: int = 0


def closing_actor(
    organization_id: UUID, source: ActionSource = ActionSource.COMMAND
) -> ActorContext:
    return ActorContext(
        actor_type=ActorType.SYSTEM,
        organization_id=organization_id,
        source=source,
        permissions=AUTO_CLOSE_PERMISSIONS,
    )


def close_unconfirmed(
    session_factory: sessionmaker[Session],
    *,
    now: datetime | None = None,
    source: ActionSource = ActionSource.COMMAND,
) -> CloseCounts:
    now = now or datetime.now(UTC)
    close = CompleteComplaintByTimeout(unit_of_work_factory(session_factory))
    counts = CloseCounts()
    for request_id, organization_id in _overdue(session_factory, now):
        try:
            closed = close.execute(closing_actor(organization_id, source), request_id, now=now)
        except Exception as error:  # One bad complaint must not stop the others.
            # Only the kind of error: a message could contain customer data.
            logger.warning(
                "complaint was not closed",
                extra={
                    "information_request_id": str(request_id),
                    "error": error.code if isinstance(error, AppError) else type(error).__name__,
                },
            )
            counts.failed += 1
        else:
            if closed:
                counts.closed += 1
            else:
                counts.skipped += 1
    return counts


def _overdue(session_factory: sessionmaker[Session], now: datetime) -> Iterator[tuple[UUID, UUID]]:
    """(question, organization), oldest first. One that fails is passed by, not tried again."""
    last: tuple[datetime, UUID] | None = None
    while True:
        statement = (
            select(
                InformationRequest.due_at,
                InformationRequest.id,
                InformationRequest.organization_id,
            )
            .where(
                InformationRequest.status == InformationRequestStatus.OPEN,
                InformationRequest.kind == InformationRequestKind.RESOLUTION_CONFIRMATION,
                InformationRequest.due_at.is_not(None),
                InformationRequest.due_at <= now,
            )
            .order_by(InformationRequest.due_at, InformationRequest.id)
            .limit(BATCH)
        )
        if last is not None:
            statement = statement.where(
                tuple_(InformationRequest.due_at, InformationRequest.id) > last
            )
        with session_factory() as session:
            rows = session.execute(statement).all()
        for due_at, request_id, organization_id in rows:
            assert due_at is not None  # noqa: S101 - the query asks for it
            last = (due_at, request_id)
            yield request_id, organization_id
        if len(rows) < BATCH:
            return
