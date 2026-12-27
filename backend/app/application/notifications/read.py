"""A person's own notifications (Doc 09 §12.5)."""

from collections.abc import Sequence
from typing import ClassVar
from uuid import UUID

from app.application.context import ActorContext
from app.application.notifications.ports import NotificationRecord
from app.application.permissions import Permission
from app.application.ports import UnitOfWorkFactory


class _OwnNotifications:
    required_permission: ClassVar[Permission] = Permission.NOTIFICATION_READ_OWN

    def __init__(self, open_unit_of_work: UnitOfWorkFactory) -> None:
        self._open_unit_of_work = open_unit_of_work


class ListNotifications(_OwnNotifications):
    def execute(
        self,
        actor: ActorContext,
        *,
        only_unread: bool = False,
        after_id: UUID | None = None,
        limit: int,
    ) -> Sequence[NotificationRecord]:
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            return uow.notifications.page(only_unread=only_unread, after_id=after_id, limit=limit)


class CountUnreadNotifications(_OwnNotifications):
    def execute(self, actor: ActorContext) -> int:
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            return uow.notifications.count_unread()


class MarkNotificationRead(_OwnNotifications):
    """Repeating it changes nothing, so it needs no key. Returns how many are still unread."""

    def execute(self, actor: ActorContext, notification_id: UUID) -> int:
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            uow.notifications.mark_read(notification_id)
            unread = uow.notifications.count_unread()
            uow.commit()
            return unread


class MarkAllNotificationsRead(_OwnNotifications):
    """All up to the newest one that the person saw. What came since then stays unread."""

    def execute(self, actor: ActorContext, up_to_id: UUID) -> int:
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            uow.notifications.mark_read_up_to(up_to_id)
            unread = uow.notifications.count_unread()
            uow.commit()
            return unread
