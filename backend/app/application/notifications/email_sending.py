"""What workers do with emails (Doc 08 §14.4).

An email that fails changes nothing in the app. Nobody is signed in here, and an event can
arrive twice, so its receipt is saved together with what comes of it.
"""

import logging
from collections.abc import Collection
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from app.application.notifications.email_events import ask_for_email, email_worker
from app.application.notifications.email_ports import (
    EmailDirectory,
    EmailMessage,
    EmailRecord,
    EmailSender,
)
from app.application.notifications.email_texts import write_email
from app.application.ports import UnitOfWork, UnitOfWorkFactory
from app.application.waiting import HELD_FOR, MAX_ATTEMPTS, spread, wait_after
from app.common.exceptions import (
    EmailRefusedError,
    PostponedError,
    ServiceUnavailableError,
    UnclearOutcomeError,
)
from app.domain.notifications.emails import (
    KEY_WORKS_FOR,
    NO_CLEAR_ANSWER,
    SERVICE_UNAVAILABLE,
    TOO_OLD_AFTER,
    WAITED_TOO_LONG,
    reason_to_skip,
)
from app.domain.notifications.enums import EmailSkip, EmailStatus

logger = logging.getLogger(__name__)

CONSUMER = "send_email"
# Longer than one call to the provider can take.
CLAIM_TIME = timedelta(minutes=2)
# Longer than any attempt in the queue should take.
FORGOTTEN_AFTER = timedelta(minutes=15)
BATCH = 200

# Made for examples. Mail to them goes to nobody, and harms the name of the sender.
_EXAMPLES = ("example.com", "example.org", "example.net")


@dataclass(frozen=True, slots=True, kw_only=True)
class AllowedAddresses:
    """To whom this server may send at all."""

    # In lower case.
    only_to: frozenset[str]
    # Without a list. Only a server for real users says yes.
    everybody: bool

    @classmethod
    def of(cls, only_to: Collection[str], *, is_deployed: bool) -> "AllowedAddresses":
        """A list always counts. Without one, a computer for development sends to nobody."""
        addresses = frozenset(address.strip().lower() for address in only_to)
        return cls(only_to=addresses, everybody=is_deployed and not addresses)

    def allow(self, address: str) -> bool:
        address = address.strip().lower()
        domain = address.rpartition("@")[2]
        if any(domain == example or domain.endswith(f".{example}") for example in _EXAMPLES):
            return False
        return self.everybody or address in self.only_to


@dataclass(frozen=True, slots=True, kw_only=True)
class _Job:
    email: EmailRecord
    message: EmailMessage
    claim: str
    now: datetime

    @property
    def key(self) -> str:
        """The same for every attempt, so an unclear one is not sent a second time."""
        return f"notification-email/{self.email.id}/{self.email.send_number}"


class SendEmail:
    """Sends one email, at most once, however often its event arrives.

    1. A short transaction checks everything again and claims the email. It also notes that the
       email may be sent from now on, because the process can die at any moment.
    2. The provider is asked, while no transaction is open.
    3. Another transaction saves the answer.

    The next attempt is a new event with a later time. It needs no permission because only a
    worker calls it, for an event that was saved together with a change.
    """

    def __init__(
        self,
        open_unit_of_work: UnitOfWorkFactory,
        # None: EMAIL_SENDER is off.
        sender: EmailSender | None,
        allowed: AllowedAddresses,
        *,
        frontend_url: str,
    ) -> None:
        self._open_unit_of_work = open_unit_of_work
        self._sender = sender
        self._allowed = allowed
        self._frontend_url = frontend_url

    def execute(
        self,
        event_id: UUID,
        organization_id: UUID,
        email_id: UUID,
        *,
        attempt: int,
        now: datetime | None = None,
    ) -> None:
        now = now or datetime.now(UTC)
        worker = email_worker(organization_id)
        with self._open_unit_of_work(worker) as uow:
            if uow.receipts.has(event_id, CONSUMER):
                return
            job = self._prepare(uow, email_id, attempt, now)
            if job is None and not uow.receipts.add(event_id, CONSUMER):
                return
            uow.commit()
        if job is None or self._sender is None:
            return

        error: Exception | None = None
        provider_id: str | None = None
        try:
            provider_id = self._sender.send(job.message, key=job.key)
        except (EmailRefusedError, ServiceUnavailableError) as caught:
            error = caught
        with self._open_unit_of_work(worker) as uow:
            # First the email and then the receipt, as above. So two workers never wait for
            # each other.
            again = self._save(uow, job, error, provider_id, attempt)
            # The same event came twice: then the other one has asked for the next attempt.
            if uow.receipts.add(event_id, CONSUMER) and again is not None:
                next_attempt, delay = again
                ask_for_email(uow, email_id, attempt=next_attempt, delay=delay)
            uow.commit()

    def _prepare(self, uow: UnitOfWork, email_id: UUID, attempt: int, now: datetime) -> _Job | None:
        """None: there is nothing to send now, and what comes of it is saved."""
        email = uow.emails.lock(email_id)
        if email.status is not EmailStatus.PENDING:
            return None
        if uow.restores.is_open():
            # It may have been sent after the backup, and nobody here knows of it.
            ask_for_email(uow, email_id, attempt=attempt, delay=HELD_FOR)
            return None
        if email.claimed_until is not None and email.claimed_until > now:
            # Another worker is sending it. If that one dies, somebody must look again.
            ask_for_email(uow, email_id, attempt=attempt, delay=CLAIM_TIME)
            return None
        context = uow.emails.context(email_id)
        skip = reason_to_skip(context.facts, now=now)
        if skip is None and self._sender is None:
            skip = EmailSkip.SENDER_OFF
        if skip is None and not self._allowed.allow(context.address):
            skip = EmailSkip.ADDRESS_NOT_ALLOWED
        if skip is not None:
            uow.emails.mark_skipped(email_id, skip)
            return None
        unclear_since = email.unclear_since
        given_up = None
        if unclear_since is not None and now - unclear_since > KEY_WORKS_FOR:
            given_up = NO_CLEAR_ANSWER
        elif now - email.requested_at > TOO_OLD_AFTER:
            given_up = WAITED_TOO_LONG
        if given_up is not None:
            self._fail(uow, email_id, given_up, unclear_since)
            return None
        claim = uuid4().hex
        uow.emails.start_sending(email_id, claim=claim, now=now, until=now + CLAIM_TIME)
        message = write_email(context, frontend_url=self._frontend_url)
        return _Job(email=email, message=message, claim=claim, now=now)

    def _save(
        self,
        uow: UnitOfWork,
        job: _Job,
        error: Exception | None,
        provider_id: str | None,
        attempt: int,
    ) -> tuple[int, timedelta] | None:
        """The next attempt, if there is one."""
        email_id = job.email.id
        current = uow.emails.lock(email_id)
        if error is None:
            # Also after somebody else took over: this is what really happened.
            if current.status is not EmailStatus.SENT:
                uow.emails.mark_sent(email_id, provider_id=provider_id)
            return None
        if current.claimed_by != job.claim:
            return None  # Too late. Whoever holds it now decides.
        # What an earlier attempt left open stays open, whatever this one says.
        unclear_since = job.email.unclear_since
        if isinstance(error, EmailRefusedError):
            error_class = str(error.details.get("error_class", "refused"))
            self._fail(uow, email_id, error_class, unclear_since)
            return None
        if isinstance(error, PostponedError):
            uow.emails.stop_sending(email_id, unclear_since=unclear_since)
            return attempt, spread(error.wait)
        if isinstance(error, UnclearOutcomeError):
            unclear_since = unclear_since or job.now
        if attempt >= MAX_ATTEMPTS:
            self._fail(uow, email_id, SERVICE_UNAVAILABLE, unclear_since)
            return None
        uow.emails.stop_sending(email_id, unclear_since=unclear_since)
        return attempt + 1, spread(wait_after(attempt))

    @staticmethod
    def _fail(
        uow: UnitOfWork, email_id: UUID, error_class: str, unclear_since: datetime | None
    ) -> None:
        logger.warning(
            "email was not sent", extra={"email_id": str(email_id), "error": error_class}
        )
        uow.emails.mark_failed(email_id, error_class=error_class, unclear_since=unclear_since)


class ResumeEmails:
    """Asks again for emails that wait, but that no event will send, for example after a crash.

    It needs no permission because only the scheduler calls it.
    """

    def __init__(self, directory: EmailDirectory, open_unit_of_work: UnitOfWorkFactory) -> None:
        self._directory = directory
        self._open_unit_of_work = open_unit_of_work

    def execute(self, *, now: datetime | None = None) -> int:
        """How many were asked for again."""
        before = (now or datetime.now(UTC)) - FORGOTTEN_AFTER
        seen: set[UUID] = set()
        resumed = 0
        while found := [
            one
            for one in self._directory.forgotten(before=before, limit=BATCH)
            if one.id not in seen
        ]:
            for one in found:
                seen.add(one.id)
                with self._open_unit_of_work(email_worker(one.organization_id)) as uow:
                    if uow.emails.lock(one.id).status is EmailStatus.PENDING:
                        ask_for_email(uow, one.id)
                        uow.commit()
                        resumed += 1
        return resumed
