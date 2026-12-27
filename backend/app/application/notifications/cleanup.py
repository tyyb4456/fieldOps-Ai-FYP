"""Deletes notifications after 90 days, read or not (ADR 0015)."""

from datetime import UTC, datetime, timedelta

from app.application.context import ActorContext
from app.application.notifications.ports import NotificationDirectory
from app.application.ports import UnitOfWorkFactory
from app.common.types import ActionSource, ActorType
from app.domain.notifications.rules import NOTIFICATION_DAYS

DELETED_AT_ONCE = 1000


class DeleteOldNotifications:
    """It needs no permission because only the scheduler calls it."""

    def __init__(
        self, directory: NotificationDirectory, open_unit_of_work: UnitOfWorkFactory
    ) -> None:
        self._directory = directory
        self._open_unit_of_work = open_unit_of_work

    def execute(self, *, now: datetime | None = None) -> int:
        """How many were deleted."""
        before = (now or datetime.now(UTC)) - timedelta(days=NOTIFICATION_DAYS)
        total = 0
        for organization_id in self._directory.organizations_with_old(before=before):
            actor = ActorContext(
                actor_type=ActorType.SYSTEM,
                organization_id=organization_id,
                source=ActionSource.WORKER,
            )
            while True:
                with self._open_unit_of_work(actor) as uow:
                    deleted = uow.notifications.delete_old(before=before, limit=DELETED_AT_ONCE)
                    uow.commit()
                total += deleted
                if deleted < DELETED_AT_ONCE:
                    break
        return total
