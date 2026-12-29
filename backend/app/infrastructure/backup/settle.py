"""What must be put right in a database that was just brought back (ADR 0016).

It believes that it is still the moment of the backup. But some emails were sent since then, some
numbers were given to complaints, and Redis has forgotten what was on its way.
"""

from collections.abc import Collection
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import psycopg
from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session, sessionmaker

from app.common.types import ActionSource, AuditOutcome, OutboxStatus
from app.domain.backups import BackupError, BackupProblem
from app.domain.notifications.emails import AFTER_RESTORE
from app.domain.notifications.enums import EmailStatus
from app.domain.organizations.enums import InvitationStatus
from app.domain.organizations.invitations import AFTER_RESTORE as INVITATION_AFTER_RESTORE
from app.infrastructure.database.models import (
    ApiMinute,
    BackgroundSign,
    NotificationEmail,
    Organization,
    OutboxEvent,
    ReferenceCounter,
    Restore,
    UserInvitation,
    WorkflowRun,
)
from app.infrastructure.execution.recovery import (
    LOOKS_BACK,
    MOVING,
    send_lost_events,
    system_actor,
    was_never_handled,
)
from app.infrastructure.execution.signs import BACKUP
from app.infrastructure.repositories.reliability import SqlAuditLog

# So far the numbers jump, so that none is given a second time. People know them from emails.
NUMBERS_LEFT_OUT = 1000
# Since the start of the workers. A restore takes a few hours at most.
_WORK_OF_TODAY = timedelta(hours=12)
AUDIT_TRIGGERS = ("keep_rows", "keep_table")


class NotSettledError(Exception):
    """Some work of before the loss is not done yet."""


@dataclass(frozen=True, slots=True, kw_only=True)
class Settled:
    lost_events: int
    organizations: int


@dataclass(frozen=True, slots=True, kw_only=True)
class Released:
    emails: int
    invitations: int


def settle(
    session_factory: sessionmaker[Session],
    *,
    backup: str,
    data_until: datetime,
    workflow_events: Collection[str],
) -> Settled:
    """In one transaction, before any program of the app starts."""
    now = datetime.now(UTC)
    with session_factory.begin() as session:
        # An older restore that nobody has finished is a part of this one.
        session.execute(delete(Restore).where(Restore.released_at.is_(None)))
        session.add(Restore(id=uuid4(), backup=backup, data_until=data_until, restored_at=now))
        # Redis is empty, so everything that was with a worker is lost.
        lost = 0
        while found := send_lost_events(
            session, workflow_events, sent_before=now, since=data_until - LOOKS_BACK
        ):
            lost += found
        session.execute(
            update(ReferenceCounter).values(
                last_number=ReferenceCounter.last_number + NUMBERS_LEFT_OUT, updated_at=func.now()
            )
        )
        # They are from before. Who is alive says so again, and a backup is what we came from.
        session.execute(delete(BackgroundSign))
        session.execute(delete(ApiMinute))
        session.add(BackgroundSign(name=BACKUP, seen_at=data_until))
        organizations = session.scalars(select(Organization.id)).all()
        for organization_id in organizations:
            _note(session, organization_id, "backup.restored", backup, data_until)
    return Settled(lost_events=lost, organizations=len(organizations))


def _note(
    session: Session, organization_id: UUID, action: str, backup: str, data_until: datetime
) -> None:
    SqlAuditLog(session, system_actor(organization_id, ActionSource.COMMAND)).record(
        action=action,
        resource_type="organization",
        resource_id=organization_id,
        changes={"backup": backup, "data_until": data_until},
    )


def protect_the_audit(connection: psycopg.Connection) -> None:
    """Switches the protection on, and then tries to break it. A trigger that was off when the
    backup was made is off after the restore too."""
    with connection.transaction():
        for name in AUDIT_TRIGGERS:
            connection.execute(f"ALTER TABLE public.audit_events ENABLE TRIGGER {name}")
    attacks = (
        "TRUNCATE public.audit_events",
        "UPDATE public.audit_events SET action = 'x' WHERE id ="
        " (SELECT id FROM public.audit_events ORDER BY created_at DESC LIMIT 1)",
        # An entry older than 36 months may go, so only a young one is a test.
        "DELETE FROM public.audit_events WHERE created_at > now() - interval '35 months' AND id ="
        " (SELECT id FROM public.audit_events ORDER BY created_at DESC LIMIT 1)",
    )
    for attack in attacks:
        try:
            with connection.transaction(force_rollback=True):
                changed = connection.execute(attack)
        except psycopg.errors.InsufficientPrivilege:
            continue
        if attack.startswith("TRUNCATE") or changed.rowcount:
            raise BackupError(
                BackupProblem.CANNOT_BE_RESTORED,
                "The entries of the audit are not protected. Do not start the app.",
            )


def open_restore(session: Session) -> Restore | None:
    return session.scalars(select(Restore).where(Restore.released_at.is_(None))).one_or_none()


def still_to_do(
    session: Session, event_types: Collection[str], workflow_events: Collection[str]
) -> dict[str, int]:
    """What the workers have to do before anybody may let the emails go."""
    event = OutboxEvent
    due = select(func.count()).where(
        event.status == OutboxStatus.PENDING,
        event.event_type.in_(event_types),
        event.available_at <= func.now(),
    )
    # The other events have records that wait, and those are looked at by themselves.
    with_a_worker = select(func.count()).where(
        event.status == OutboxStatus.DISPATCHED,
        event.dispatched_at > func.now() - _WORK_OF_TODAY,
        event.event_type.in_(workflow_events),
        was_never_handled(),
    )
    runs = (
        select(func.count())
        .select_from(WorkflowRun)
        .where(
            WorkflowRun.execution_status.in_(MOVING),
            # Without one it is a run that has not begun, and its event is counted above.
            WorkflowRun.graph_version.is_not(None),
        )
    )
    questions = {
        "events to send": due,
        "events that a worker has": with_a_worker,
        "workflows that go on": runs,
    }
    found = {name: session.scalar(question) or 0 for name, question in questions.items()}
    return {name: count for name, count in found.items() if count}


def release(session_factory: sessionmaker[Session]) -> Released:
    """What waits may have been sent already. So an admin decides about each, in the app."""
    now = datetime.now(UTC)
    with session_factory.begin() as session:
        restore = open_restore(session)
        if restore is None:
            raise NotSettledError("No restore is open.")
        email = NotificationEmail
        emails = session.scalars(
            update(email)
            .where(email.status == EmailStatus.PENDING)
            .values(
                status=EmailStatus.FAILED,
                reason=AFTER_RESTORE,
                unclear_since=func.coalesce(email.unclear_since, restore.restored_at),
                claimed_by=None,
                claimed_until=None,
            )
            .returning(email.id)
        ).all()
        invitation = UserInvitation
        invitations = session.execute(
            update(invitation)
            .where(invitation.status == InvitationStatus.PENDING_SEND)
            .values(
                status=InvitationStatus.FAILED,
                last_error_class=INVITATION_AFTER_RESTORE,
                claimed_by=None,
                claimed_until=None,
            )
            .returning(invitation.id, invitation.organization_id)
        ).all()
        for invitation_id, organization_id in invitations:
            SqlAuditLog(session, system_actor(organization_id, ActionSource.COMMAND)).record(
                action="invitation.sent",
                resource_type="user_invitation",
                resource_id=invitation_id,
                outcome=AuditOutcome.FAILED,
                code=INVITATION_AFTER_RESTORE,
            )
        restore.released_at = now
    return Released(emails=len(emails), invitations=len(invitations))
