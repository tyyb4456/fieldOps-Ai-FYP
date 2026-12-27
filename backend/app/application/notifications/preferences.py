"""Does a person want emails? The list in the app always has everything (ADR 0015)."""

from typing import ClassVar

from app.application.context import ActorContext
from app.application.permissions import Permission
from app.application.ports import UnitOfWorkFactory


class SwitchEmails:
    """For this person, in every role and organization. Repeating it changes nothing."""

    required_permission: ClassVar[Permission] = Permission.NOTIFICATION_READ_OWN

    def __init__(self, open_unit_of_work: UnitOfWorkFactory) -> None:
        self._open_unit_of_work = open_unit_of_work

    def execute(self, actor: ActorContext, *, enabled: bool) -> None:
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            uow.notifications.switch_emails(enabled=enabled)
            uow.commit()
