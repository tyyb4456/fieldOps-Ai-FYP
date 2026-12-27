"""One reminder for a question that a customer has not answered (Doc 08 §14.1)."""

import logging
from datetime import UTC, datetime, timedelta

from app.application.context import ActorContext
from app.application.information_requests.ports import (
    InformationRequestRecord,
    OpenQuestion,
    QuestionDirectory,
)
from app.application.notifications.notify import notify_reminder
from app.application.permissions import REMINDER_PERMISSIONS
from app.application.ports import UnitOfWork, UnitOfWorkFactory
from app.common.exceptions import AppError
from app.common.types import ActionSource, ActorType
from app.domain.information_requests.enums import (
    InformationRequestKind,
    InformationRequestStatus,
)
from app.domain.notifications.rules import QUESTION_REMINDER_DAYS

logger = logging.getLogger(__name__)

BATCH = 100
# No organization can remind earlier, so younger questions are not even looked at.
_EARLIEST = timedelta(days=1)


class SendReminders:
    """Never a second one, and none after the answer: both are checked while the question is
    locked. Two at once do no harm.

    It needs no permission because only the scheduler calls it.
    """

    def __init__(self, directory: QuestionDirectory, open_unit_of_work: UnitOfWorkFactory) -> None:
        self._directory = directory
        self._open_unit_of_work = open_unit_of_work

    def execute(self, *, now: datetime | None = None) -> int:
        """How many questions somebody was reminded of."""
        now = now or datetime.now(UTC)
        reminded = 0
        last: OpenQuestion | None = None
        while found := self._directory.never_reminded(
            created_before=now - _EARLIEST, after=last, limit=BATCH
        ):
            for question in found:
                last = question
                try:
                    reminded += self._remind(question, now)
                except Exception as error:  # One bad question must not stop the others.
                    # Only the kind of error: a message could contain customer data.
                    logger.warning(
                        "nobody was reminded",
                        extra={
                            "information_request_id": str(question.id),
                            "error": error.code
                            if isinstance(error, AppError)
                            else type(error).__name__,
                        },
                    )
        return reminded

    def _remind(self, found: OpenQuestion, now: datetime) -> bool:
        actor = ActorContext(
            actor_type=ActorType.SYSTEM,
            organization_id=found.organization_id,
            source=ActionSource.WORKER,
            permissions=REMINDER_PERMISSIONS,
        )
        with self._open_unit_of_work(actor) as uow:
            question = uow.information_requests.get(found.id)
            if not self._is_due(uow, question, now):
                return False
            # The same order as for an answer, so the two wait for each other.
            uow.lifecycle.get(question.complaint_id, lock=True)
            question = uow.information_requests.get(found.id, lock=True)
            if not self._is_due(uow, question, now):
                return False
            uow.information_requests.mark_reminded(question.id)
            notify_reminder(uow, question)
            uow.commit()
            return True

    @staticmethod
    def _is_due(uow: UnitOfWork, question: InformationRequestRecord, now: datetime) -> bool:
        if question.status is not InformationRequestStatus.OPEN or question.reminder_count:
            return False
        if question.due_at is not None and question.due_at <= now:
            return False  # It closes at any moment.
        days = QUESTION_REMINDER_DAYS
        if question.kind is InformationRequestKind.RESOLUTION_CONFIRMATION:
            days = uow.lifecycle.settings().confirmation_reminder_days
        return question.created_at + timedelta(days=days) <= now
