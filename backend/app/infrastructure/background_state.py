"""Asks the database and Redis how the background work is (ADR 0016).

It looks at all organizations, and gives out only numbers and times. It must stay quick when
something is wrong: a question gets two seconds and everything together ten. What has no answer by
then is "not known". It has a connection of its own, so a full pool of the app does not matter.
"""

import logging
import shutil
import socket
import ssl
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast
from urllib.parse import urlsplit

import redis
from cryptography import x509
from redis.backoff import NoBackoff
from redis.retry import Retry
from sqlalchemy import ColumnElement, and_, create_engine, exists, func, or_, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import NullPool

from app.application.background_state import (
    EMAIL_TOO_LONG,
    Disk,
    Facts,
    Hanging,
    Requests,
    Work,
)
from app.application.imports.events import IMPORT
from app.application.invitations.events import INVITATION
from app.application.knowledge.events import JOB
from app.application.notifications.email_events import EMAIL
from app.common.types import OutboxStatus, TaskFailureStatus
from app.config import EmailSenderChoice, MalwareScanner, Settings
from app.domain.backups import BackupProblem
from app.domain.evidence.enums import EvidenceStatus
from app.domain.knowledge.documents import OPEN_JOBS
from app.domain.notifications.emails import AFTER_RESTORE
from app.domain.notifications.enums import EmailStatus
from app.domain.organizations.enums import InvitationStatus
from app.domain.retention.rules import Stop
from app.domain.setup.imports import AT_WORK
from app.domain.workflows.enums import WorkflowExecutionStatus
from app.infrastructure.database.base import TenantBase
from app.infrastructure.database.limited import limit_answers
from app.infrastructure.database.models import (
    ApiMinute,
    Erasure,
    EvidenceItem,
    ImportJob,
    IngestionJob,
    NotificationEmail,
    OutboxEvent,
    Restore,
    RetentionDay,
    RetentionSwitch,
    TaskFailure,
    UserInvitation,
    WorkflowRun,
)
from app.infrastructure.execution.recovery import is_stalled
from app.infrastructure.execution.signs import (
    BACKUP,
    BACKUP_FAILED,
    BACKUP_TRIED,
    BEAT,
    DISPATCHER,
    LOST_FILES,
    SCANNER,
    job_sign,
    queue_sign,
    seen,
)
from app.infrastructure.retention.by_age import BY_AGE

logger = logging.getLogger(__name__)

SECONDS_FOR_ONE = 2
SECONDS_FOR_ALL = 10.0


@dataclass(frozen=True, slots=True, kw_only=True)
class Expected:
    """What this server should have. The workers know it, and nobody can forget to add it here."""

    queues: tuple[str, ...]
    slow_queues: frozenset[str]
    # By the name of its task: when a good run is too long ago.
    regular_jobs: Mapping[str, timedelta]
    # A task of these is a workflow run that was given up.
    workflow_tasks: frozenset[str]


def _redis_answers(url: str) -> bool:
    try:
        with redis.Redis.from_url(
            url, socket_connect_timeout=1, socket_timeout=1, retry=Retry(NoBackoff(), 0)
        ) as client:
            client.ping()
    except (redis.RedisError, OSError):
        return False
    return True


def _of(name: str, record: type[TenantBase]) -> ColumnElement[bool]:
    return and_(
        OutboxEvent.organization_id == record.organization_id,
        OutboxEvent.aggregate_type == name,
        OutboxEvent.aggregate_id == record.id,
        OutboxEvent.status == OutboxStatus.PENDING,
    )


def _planned(name: str, record: type[TenantBase]) -> ColumnElement[bool]:
    """Its next try has a time, so it waits as it should."""
    return exists().where(_of(name, record), OutboxEvent.available_at > func.now())


def _why(failure: tuple[datetime, int | None] | None) -> str | None:
    if failure is None:
        return None
    # A number of a newer version of the app is not known here.
    known = {problem.value: problem for problem in BackupProblem}
    return known.get(failure[1] or 0, BackupProblem.UNEXPECTED).words


@dataclass(frozen=True, slots=True)
class _Questions:
    session: Session
    settings: Settings
    expected: Expected

    def _hanging(self, since: Any, *where: ColumnElement[bool]) -> Hanging | None:
        found = self.session.execute(
            select(func.count(), func.now() - func.min(since)).where(*where)
        ).one()
        count, oldest = cast(tuple[int, timedelta | None], tuple(found))
        return None if oldest is None else Hanging(count=count, oldest=max(oldest, timedelta(0)))

    def signs(self) -> dict[str, object]:
        now: datetime = self.session.scalar(select(func.now()))  # type: ignore[assignment]
        rows = seen(self.session)

        def age(name: str) -> timedelta | None:
            return max(now - rows[name][0], timedelta(0)) if name in rows else None

        scanner = rows.get(SCANNER)
        return {
            "dispatcher": age(DISPATCHER),
            "beat": age(BEAT),
            "queues": {queue: age(queue_sign(queue)) for queue in self.expected.queues},
            "slow_queues": self.expected.slow_queues,
            "regular_jobs": {
                name: (age(job_sign(name)), allowed)
                for name, allowed in self.expected.regular_jobs.items()
            },
            "scanner": age(SCANNER),
            "signatures_days": None if scanner is None else scanner[1],
            "backup": age(BACKUP),
            "backup_problem": _why(rows.get(BACKUP_FAILED)),
            "restore_test": age(BACKUP_TRIED),
            "lost_files": (rows[LOST_FILES][1] or 0) if LOST_FILES in rows else 0,
        }

    def api(self) -> dict[str, object]:
        def in_minutes(minutes: int, what: Any) -> Any:
            begins = func.now() - timedelta(minutes=minutes)
            return func.coalesce(func.sum(what).filter(ApiMinute.minute > begins), 0)

        age, counted, failed, counted_long, slow = self.session.execute(
            select(
                func.now() - func.max(ApiMinute.seen_at),
                in_minutes(5, ApiMinute.requests),
                in_minutes(5, ApiMinute.failed),
                in_minutes(10, ApiMinute.requests),
                in_minutes(10, ApiMinute.slow),
            )
        ).one()
        return {
            "api": None if age is None else max(age, timedelta(0)),
            "requests": Requests(
                counted=counted, failed=failed, counted_long=counted_long, slow=slow
            ),
        }

    def restores(self) -> dict[str, object]:
        since = self.session.scalar(
            select(func.now() - Restore.restored_at).where(Restore.released_at.is_(None))
        )
        return {"open_restore": since}

    def deletions(self) -> dict[str, object]:
        """Of old data, and of what somebody has asked for (ADR 0016)."""
        switch = self.session.get(RetentionSwitch, BY_AGE)
        is_on = switch is not None and switch.is_on
        why = []
        if switch is not None and switch.stopped is not None:
            known = {stop.value: stop.words for stop in Stop}
            why.append(known.get(switch.stopped, switch.stopped))
        if is_on:
            newest = select(func.max(RetentionDay.day)).scalar_subquery()
            kinds = self.session.scalars(
                select(RetentionDay.kind)
                .where(RetentionDay.day == newest, ~RetentionDay.is_fine)
                .order_by(RetentionDay.kind)
            ).all()
            if kinds:
                why.append(f"{Stop.MUCH_MORE.words} ({', '.join(kinds)})")
        return {
            "deletion_stopped": tuple(why),
            "erasures": self._hanging(
                Erasure.requested_at,
                or_(Erasure.finished_at.is_(None), Erasure.provider_done_at.is_(None)),
            ),
            "switched_off": () if is_on else ("deletion of old data",),
        }

    def events(self) -> dict[str, object]:
        pending = OutboxEvent.status == OutboxStatus.PENDING
        # Not ``available_at``: each try that does not work moves it.
        return {
            "events": self._hanging(
                OutboxEvent.due_at,
                pending,
                OutboxEvent.due_at <= func.now(),
            )
        }

    def failed_tasks(self) -> dict[str, object]:
        rows = self.session.execute(
            select(TaskFailure.task_name, func.count())
            .where(TaskFailure.status == TaskFailureStatus.OPEN)
            .group_by(TaskFailure.task_name)
        )
        found: dict[str, int] = {name: count for name, count in rows}
        workflows = sum(found.pop(name, 0) for name in self.expected.workflow_tasks)
        return {"failed_tasks": found, "failed_workflows": workflows}

    def workflows(self) -> dict[str, object]:
        stall_seconds = self.settings.workflow_stall_seconds
        waiting = self.session.scalar(
            select(func.count())
            .select_from(WorkflowRun)
            .where(
                WorkflowRun.execution_status.in_(
                    (
                        WorkflowExecutionStatus.WAITING_FOR_HUMAN,
                        WorkflowExecutionStatus.WAITING_FOR_EXTERNAL_INPUT,
                    )
                )
            )
        )
        return {
            "stalled_workflows": self._hanging(
                # Not ``updated_at``: each try of the reconciler moves it.
                WorkflowRun.updated_at
                - func.make_interval(0, 0, 0, 0, 0, 0, WorkflowRun.recover_count * stall_seconds),
                or_(
                    is_stalled(stall_seconds),
                    and_(
                        WorkflowRun.execution_status.in_(
                            (WorkflowExecutionStatus.PENDING, WorkflowExecutionStatus.RUNNING)
                        ),
                        WorkflowRun.recover_count > 0,
                    ),
                ),
            ),
            "waits": {"workflows that wait for a person": waiting or 0},
        }

    def emails(self) -> dict[str, object]:
        email = NotificationEmail
        now = func.now()
        return {
            Work.EMAILS: self._hanging(
                email.requested_at,
                email.status == EmailStatus.PENDING,
                or_(~_planned(EMAIL, email), email.requested_at < now - EMAIL_TOO_LONG),
            ),
            "refused_emails": self.session.scalar(
                select(func.count())
                .select_from(email)
                .where(
                    email.status == EmailStatus.FAILED,
                    email.updated_at > now - timedelta(hours=1),
                    # Nobody has refused those.
                    email.reason != AFTER_RESTORE,
                )
            )
            or 0,
        }

    def invitations(self) -> dict[str, object]:
        invitation = UserInvitation
        return {
            Work.INVITATIONS: self._hanging(
                invitation.updated_at,
                invitation.status == InvitationStatus.PENDING_SEND,
                ~_planned(INVITATION, invitation),
            )
        }

    def imports(self) -> dict[str, object]:
        return {
            Work.IMPORTS: self._hanging(
                ImportJob.updated_at,
                ImportJob.status.in_(AT_WORK),
                # Always true for these, and so the index is used.
                ImportJob.purged_at.is_(None),
                ~_planned(IMPORT, ImportJob),
            )
        }

    def documents(self) -> dict[str, object]:
        return {
            Work.DOCUMENTS: self._hanging(
                IngestionJob.updated_at,
                IngestionJob.status.in_(OPEN_JOBS),
                ~_planned(JOB, IngestionJob),
            )
        }

    def file_checks(self) -> dict[str, object]:
        file = EvidenceItem
        found = self._hanging(
            file.created_at,
            file.status == EvidenceStatus.CHECKING,
            # Always true for these, and so the index is used.
            or_(file.used_for.is_(None), file.status != EvidenceStatus.AVAILABLE),
        )
        if self.settings.malware_scanner is MalwareScanner.OFF:
            # They wait until somebody sets one up.
            count = 0 if found is None else found.count
            return {"waits": {"files that wait, because the scanner is off": count}}
        return {Work.FILE_CHECKS: found}


def disks(folders: Mapping[str, Path | None]) -> dict[str, Disk]:
    """Each disk once, with the first thing that is on it."""
    found: dict[int, tuple[str, Disk]] = {}
    for name, folder in folders.items():
        if folder is None:
            continue
        # It is made with the first file.
        there = next((one for one in (folder, *folder.parents) if one.exists()), None)
        if there is None:
            continue
        try:
            device, usage = there.stat().st_dev, shutil.disk_usage(there)
        except OSError:
            continue  # Files that cannot be reached have an alert of their own.
        found.setdefault(device, (name, Disk(free=usage.free, total=usage.total)))
    return dict(found.values())


def certificate_days(address: str, name: str) -> int | None:
    """How long the certificate at ``address`` is still good for ``name``. None: no answer. It is
    not checked here: also one that is over must be seen."""
    host, _, port = address.partition(":")
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    try:
        with (
            socket.create_connection((host, int(port or 443)), timeout=SECONDS_FOR_ONE) as plain,
            context.wrap_socket(plain, server_hostname=name) as secured,
        ):
            certificate = secured.getpeercert(binary_form=True)
    except (OSError, ValueError):
        return None
    if certificate is None:
        return None
    ends = x509.load_der_x509_certificate(certificate).not_valid_after_utc
    return (ends - datetime.now(UTC)).days


def look(settings: Settings, expected: Expected) -> Facts:
    """Never raises because something is away: that is an answer too."""
    off = []
    if settings.malware_scanner is MalwareScanner.OFF:
        off.append("virus scanner")
    if settings.email_sender is EmailSenderChoice.OFF:
        off.append("emails")
    if not settings.expects_backups:
        off.append("backups")
    facts = Facts(
        redis=_redis_answers(settings.redis_url.get_secret_value()),
        has_scanner=settings.malware_scanner is MalwareScanner.CLAMAV,
        has_backups=settings.expects_backups,
        switched_off=tuple(off),
        disks=disks({"files": settings.storage_folder, "backups": settings.backup_folder}),
    )
    if settings.proxy_address is not None:
        name = urlsplit(settings.frontend_url).hostname or ""
        days = certificate_days(settings.proxy_address, name)
        if days is None:
            facts = replace(facts, not_known=("certificate",))
        facts = replace(facts, certificate_days=days)
    engine = create_engine(
        settings.database_url.get_secret_value(),
        poolclass=NullPool,
        hide_parameters=True,
        connect_args={
            "connect_timeout": SECONDS_FOR_ONE,
            "options": f"-c statement_timeout={SECONDS_FOR_ONE * 1000} -c timezone=UTC",
            "application_name": "fieldops-state",
        },
    )
    limit_answers(engine, statement_ms=SECONDS_FOR_ONE * 1000)
    try:
        return _ask_all(sessionmaker(engine), settings, expected, facts)
    finally:
        engine.dispose()


def _ask_all(
    session_factory: sessionmaker[Session], settings: Settings, expected: Expected, facts: Facts
) -> Facts:
    end = time.monotonic() + SECONDS_FOR_ALL
    try:
        with session_factory() as session:
            session.scalar(select(1))
    except SQLAlchemyError:
        return replace(facts, database=False)

    values: dict[str, Any] = {}
    hanging: dict[Work, Hanging] = {}
    waits: dict[str, int] = {}
    off: tuple[str, ...] = facts.switched_off
    not_known: list[str] = list(facts.not_known)
    for name in (
        "signs", "api", "events", "failed_tasks", "workflows", "emails", "invitations", "imports",
        "documents", "file_checks", "restores", "deletions",
    ):  # fmt: skip
        if time.monotonic() > end:
            not_known.append(name)
            continue
        try:
            with session_factory() as session:
                ask: Callable[[], dict[str, object]] = getattr(
                    _Questions(session, settings, expected), name
                )
                found: dict[Any, Any] = ask()
        except SQLAlchemyError as error:
            logger.warning(
                "the state is not known",
                extra={"kind": name, "error_type": type(error).__name__},
            )
            not_known.append(name)
            continue
        waits.update(found.pop("waits", {}))
        off += found.pop("switched_off", ())
        for key, value in found.items():
            if isinstance(key, Work):
                if value is not None:
                    hanging[key] = value
            else:
                values[key] = value
    return replace(
        facts,
        **values,
        hanging=hanging,
        waits=waits,
        switched_off=off,
        not_known=tuple(not_known),
    )
