"""Emails that failed, for admins (Doc 09 §28.2)."""

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import ClassVar
from uuid import UUID

from app.application.context import ActorContext
from app.application.notifications.email_events import EMAIL, ask_for_email
from app.application.notifications.email_ports import FailedEmail
from app.application.paging import Page
from app.application.permissions import Permission
from app.application.ports import UnitOfWorkFactory
from app.common.exceptions import EmailNotFailedError
from app.domain.notifications.emails import KEY_OF_ANOTHER_TEXT, KEY_WORKS_FOR
from app.domain.notifications.enums import EmailStatus


class ListFailedEmails:
    required_permission: ClassVar[Permission] = Permission.SETUP_READ

    def __init__(self, open_unit_of_work: UnitOfWorkFactory) -> None:
        self._open_unit_of_work = open_unit_of_work

    def execute(self, actor: ActorContext, page: Page) -> Sequence[FailedEmail]:
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            return uow.emails.failed(page)


class SendEmailAgain:
    """A worker sends it, after the same checks as the first time.

    One that may have arrived keeps its key as long as the provider remembers it. So even an
    admin who presses the button cannot make a second email of it within that time. Only when the
    text has changed since then, the old key can never work, and the admin has read that the
    first one may have arrived.
    """

    required_permission: ClassVar[Permission] = Permission.USER_MANAGE
    _operation = "email.send_again"

    def __init__(self, open_unit_of_work: UnitOfWorkFactory) -> None:
        self._open_unit_of_work = open_unit_of_work

    def execute(self, actor: ActorContext, email_id: UUID, *, idempotency_key: str) -> None:
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            stored = uow.idempotency.begin(
                operation=self._operation, key=idempotency_key, request={"email_id": email_id}
            )
            if stored is not None:
                return
            email = uow.emails.lock(email_id)
            if email.status is not EmailStatus.FAILED:
                raise EmailNotFailedError()
            keeps_key = (
                email.reason != KEY_OF_ANOTHER_TEXT
                and email.unclear_since is not None
                and datetime.now(UTC) - email.unclear_since <= KEY_WORKS_FOR
            )
            uow.emails.ask_again(email_id, new_key=not keeps_key)
            ask_for_email(uow, email_id)
            uow.audit.record(
                action="email.requested_again", resource_type=EMAIL, resource_id=email_id
            )
            uow.idempotency.complete(
                operation=self._operation, key=idempotency_key, resource_id=email_id, result={}
            )
            uow.commit()
