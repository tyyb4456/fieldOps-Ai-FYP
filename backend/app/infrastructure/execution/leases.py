"""The lease of a workflow run: one worker at a time advances it (Doc 06 §13, ADR 0002).

A lease is a row in ``workflow_leases`` with an owner, an end time, and a fencing token. Taking
it over after it ran out raises the token by one, so the use cases can refuse a worker that
lost it and did not notice (``WorkflowLeases.check``). While the work runs, a thread renews the
lease three times per lease time. Only the database's clock is used.
"""

import logging
import os
import socket
import threading
from types import TracebackType
from typing import Self
from uuid import UUID, uuid4

from sqlalchemy import func, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, sessionmaker

from app.application.workflow_runs.ports import Fence
from app.common.exceptions import WorkflowBusyError
from app.infrastructure.database.models import WorkflowLease

logger = logging.getLogger(__name__)


def new_owner() -> str:
    """Unique for each holding, and readable for people who look at the table."""
    return f"{socket.gethostname()}:{os.getpid()}:{uuid4().hex[:8]}"


def _until(seconds: int) -> object:
    return func.now() + func.make_interval(0, 0, 0, 0, 0, 0, seconds)


def take_lease(
    session_factory: sessionmaker[Session],
    organization_id: UUID,
    run_id: UUID,
    *,
    owner: str,
    seconds: int,
) -> Fence:
    """Raises ``WorkflowBusyError`` while somebody else holds it."""
    statement = (
        insert(WorkflowLease)
        .values(
            id=run_id,
            organization_id=organization_id,
            owner=owner,
            fencing_token=1,
            lease_until=_until(seconds),
            heartbeat_at=func.now(),
        )
        .on_conflict_do_update(
            index_elements=[WorkflowLease.id],
            set_={
                "owner": owner,
                "fencing_token": WorkflowLease.fencing_token + 1,
                "lease_until": _until(seconds),
                "heartbeat_at": func.now(),
                "updated_at": func.now(),
            },
            # Free, or ran out: the holder died or stopped renewing.
            where=text("workflow_leases.owner IS NULL OR workflow_leases.lease_until < now()"),
        )
        .returning(WorkflowLease.fencing_token)
    )
    with session_factory.begin() as session:
        token = session.scalar(statement)
    if token is None:
        raise WorkflowBusyError()
    return Fence(run_id=run_id, token=token)


def renew_lease(
    session_factory: sessionmaker[Session], fence: Fence, *, owner: str, seconds: int
) -> bool:
    """False when somebody else took it over."""
    with session_factory.begin() as session:
        renewed = session.scalar(
            update(WorkflowLease)
            .where(
                WorkflowLease.id == fence.run_id,
                WorkflowLease.fencing_token == fence.token,
                WorkflowLease.owner == owner,
            )
            .values(lease_until=_until(seconds), heartbeat_at=func.now(), updated_at=func.now())
            .returning(WorkflowLease.id)
        )
    return renewed is not None


def release_lease(session_factory: sessionmaker[Session], fence: Fence, *, owner: str) -> None:
    """Releasing a lease that was taken over changes nothing."""
    with session_factory.begin() as session:
        session.execute(
            update(WorkflowLease)
            .where(
                WorkflowLease.id == fence.run_id,
                WorkflowLease.fencing_token == fence.token,
                WorkflowLease.owner == owner,
            )
            .values(owner=None, lease_until=None, updated_at=func.now())
        )


def lease_holder(session_factory: sessionmaker[Session], run_id: UUID) -> tuple[str | None, int]:
    """Owner and token now. For tests and people."""
    with session_factory() as session:
        row = session.execute(
            select(WorkflowLease.owner, WorkflowLease.fencing_token).where(
                WorkflowLease.id == run_id
            )
        ).one_or_none()
    return (None, 0) if row is None else (row.owner, row.fencing_token)


class HeldLease:
    """``with HeldLease(...) as held``: takes the lease, renews it in a thread, and releases it.

    ``lost`` becomes true when a renewal finds the lease taken over. The work must then stop
    writing; the use cases refuse it anyway, because of the fencing token.
    """

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        organization_id: UUID,
        run_id: UUID,
        *,
        seconds: int,
    ) -> None:
        self._session_factory = session_factory
        self._organization_id = organization_id
        self._run_id = run_id
        self._seconds = seconds
        self.owner = new_owner()
        self._stop = threading.Event()
        self._lost = threading.Event()
        self._thread: threading.Thread | None = None
        self._fence: Fence | None = None

    @property
    def fence(self) -> Fence:
        if self._fence is None:
            raise RuntimeError("the lease is not held")
        return self._fence

    @property
    def lost(self) -> bool:
        return self._lost.is_set()

    def __enter__(self) -> Self:
        self._fence = take_lease(
            self._session_factory,
            self._organization_id,
            self._run_id,
            owner=self.owner,
            seconds=self._seconds,
        )
        self._thread = threading.Thread(
            target=self._renew, name=f"lease-{self._run_id}", daemon=True
        )
        self._thread.start()
        return self

    def _renew(self) -> None:
        interval = self._seconds / 3
        while not self._stop.wait(interval):
            try:
                held = renew_lease(
                    self._session_factory, self.fence, owner=self.owner, seconds=self._seconds
                )
            except Exception:
                logger.warning(
                    "workflow lease was not renewed", extra={"run_id": str(self._run_id)}
                )
                continue
            if not held:
                self._lost.set()
                logger.warning("workflow lease was taken over", extra={"run_id": str(self._run_id)})
                return

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join()
        if self._fence is not None:
            try:
                release_lease(self._session_factory, self._fence, owner=self.owner)
            except Exception:
                # It runs out by itself.
                logger.warning(
                    "workflow lease was not released", extra={"run_id": str(self._run_id)}
                )
