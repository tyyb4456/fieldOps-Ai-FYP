"""Processes, Redis, and the complaint of one proof test.

Each test has its own organization, its own Redis keys (``global_keyprefix``), and its own
dispatcher and workers, which it starts and kills itself. The database is the temporary one of
the integration tests.
"""

import os
import signal
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TypeVar
from uuid import UUID, uuid4

import pytest
import redis
from celery import Celery
from pydantic import SecretStr
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session, sessionmaker

from app.application.reviews.complaint_decisions import ApproveComplaint
from app.common.types import OutboxStatus
from app.config import Settings
from app.domain.approvals.enums import ApprovalType
from app.domain.workflows.enums import WorkflowExecutionStatus
from app.infrastructure.database.models import (
    ApprovalRequest,
    EventReceipt,
    OutboxEvent,
    WorkflowLease,
    WorkflowRun,
    WorkOrder,
)
from app.infrastructure.outbox.dispatcher import SavedEvent
from app.workers.celery_app import build_celery
from app.workers.jobs import Queue
from app.workers.workflow import WORKFLOW_TASK, WorkflowEnvelope
from app.workflows.ports import RECEIPT_CONSUMER
from tests.integration.test_intake import make_intake
from tests.integration.test_work import Work
from tests.integration.world import build_world

Factory = sessionmaker[Session]
T = TypeVar("T")
BACKEND = Path(__file__).resolve().parents[3]
# A database of its own on the Redis server, so a worker of the app never sees these messages.
REDIS_URL = os.environ.get("PROOF_REDIS_URL", "redis://localhost:6379/14")
LEASE_SECONDS = 6
S = WorkflowExecutionStatus
WINDOWS = sys.platform == "win32"
# A new process can take long to start on a busy Windows machine.
START_SECONDS = 180


@pytest.fixture(params=["solo", "prefork"])
def pool(request: pytest.FixtureRequest) -> str:
    """The Celery pool of the workers. Windows has no prefork pool (Celery's billiard needs
    fork), so CI runs those on Ubuntu (ADR 0011, recommendation 18)."""
    value = str(request.param)
    if value == "prefork" and WINDOWS:
        pytest.skip("the prefork pool needs Linux")
    return value


class Proof:
    def __init__(
        self, factory: Factory, settings: Settings, work: Work, prefix: str, folder: Path
    ) -> None:
        self.factory = factory
        self.settings = settings
        self.work = work
        self.world = work.world
        self.prefix = prefix
        self.folder = folder
        self.processes: list[tuple[str, subprocess.Popen[bytes]]] = []
        self.client: Celery = build_celery(
            settings.model_copy(update={"redis_url": SecretStr(REDIS_URL)})
        )
        self.client.conf.broker_transport_options = {
            **self.client.conf.broker_transport_options,
            "global_keyprefix": prefix,
        }
        self.redis = redis.Redis.from_url(REDIS_URL)

    # --- Processes ------------------------------------------------------------------------

    def env(self, **extra: str) -> dict[str, str]:
        url = self.settings.database_url.get_secret_value()
        inherited = {name: value for name, value in os.environ.items() if name != "PROOF_FAULT"}
        values = {
            **inherited,
            "PYTHONUNBUFFERED": "1",
            "APP_ENV": "test",
            "DATABASE_URL": url,
            "REDIS_URL": REDIS_URL,
            "INVESTIGATION_MODEL": "off",
            "WORKFLOW_LEASE_SECONDS": str(LEASE_SECONDS),
            "LOG_LEVEL": "INFO",
            "PROOF_KEYPREFIX": self.prefix,
            "PROOF_ORGANIZATION": str(self.world.organization_id),
            "PROOF_FAULT_MARKER": str(self.folder / "fault-fired"),
            **extra,
        }
        return values

    def _start(self, role: str, arguments: list[str], env: dict[str, str], ready: str) -> Any:
        """Returns when the process has said ``ready``, so a test's own waits do not include
        the start."""
        name = f"{role}{len(self.processes) + 1}"
        path = self.folder / f"{name}.log"
        log = path.open("wb")
        process = subprocess.Popen(  # noqa: S603 - this interpreter, our own modules
            [sys.executable, *arguments],
            cwd=BACKEND,
            env=self.env(**env),
            stdout=log,
            stderr=subprocess.STDOUT,
            # Its own group, so a kill takes the children of a prefork pool too.
            start_new_session=not WINDOWS,
        )
        self.processes.append((name, process))
        self.wait_until(
            lambda: ready in path.read_text(errors="replace") or process.poll() is not None,
            f"{name} started",
            START_SECONDS,
        )
        return process

    def worker(self, pool: str = "solo", queues: str = "workflow", **env: str) -> Any:
        return self._start(
            "worker",
            [
                "-m",
                "celery",
                "-A",
                "tests.integration.proof.worker_app",
                "worker",
                "-P",
                pool,
                "-c",
                "1",
                "-Q",
                queues,
                "-n",
                f"proof-{uuid4().hex[:8]}@%h",
                "-l",
                "INFO",
                "--without-gossip",
                "--without-mingle",
                "--without-heartbeat",
            ],
            env,
            " ready.",
        )

    def dispatcher(self, **env: str) -> Any:
        return self._start(
            "dispatcher", ["-m", "tests.integration.proof.dispatcher"], env, "dispatcher ready"
        )

    def kill(self, process: Any) -> None:
        if process.poll() is None:
            if sys.platform == "win32":
                process.kill()
            else:
                os.killpg(process.pid, signal.SIGKILL)
        process.wait(timeout=20)

    def kill_all(self) -> None:
        for _, process in self.processes:
            self.kill(process)

    def logs(self) -> str:
        parts = []
        for name, _ in self.processes:
            text = (self.folder / f"{name}.log").read_text(errors="replace")
            parts.append(f"--- {name} (last lines) ---\n" + "\n".join(text.splitlines()[-40:]))
        return "\n".join(parts)

    def wait_until(self, check: Callable[[], T | None], what: str, timeout: float = 60) -> T:
        end = time.monotonic() + timeout
        while True:
            value = check()
            if value:
                return value
            if time.monotonic() > end:
                raise AssertionError(f"timed out after {timeout} s: {what}\n{self.logs()}")
            time.sleep(0.1)

    # --- Redis ----------------------------------------------------------------------------

    def backlog(self) -> tuple[int, int]:
        """Messages in the workflow queue, and messages that a worker holds."""
        return (
            int(self.redis.llen(f"{self.prefix}{Queue.WORKFLOW.value}")),
            int(self.redis.hlen(f"{self.prefix}unacked")),
        )

    def publish(self, event_id: UUID) -> None:
        """The event's message once more, as a broker or a dispatcher could send it."""
        self.client.send_task(
            WORKFLOW_TASK,
            args=[WorkflowEnvelope.of(self.saved(event_id)).to_message()],
            queue=Queue.WORKFLOW.value,
            task_id=str(event_id),
        )

    # --- The database ---------------------------------------------------------------------

    def saved(self, event_id: UUID) -> SavedEvent:
        with self.factory() as session:
            row = session.get_one(OutboxEvent, event_id)
            return SavedEvent(
                id=row.id,
                organization_id=row.organization_id,
                event_type=row.event_type,
                aggregate_id=row.aggregate_id,
                payload=row.payload,
                correlation_id=row.correlation_id,
            )

    def event_id(self, complaint_id: UUID, event_type: str) -> UUID:
        """The newest event of this type for the complaint."""
        with self.factory() as session:
            found = session.scalar(
                select(OutboxEvent.id)
                .where(
                    OutboxEvent.organization_id == self.world.organization_id,
                    OutboxEvent.event_type == event_type,
                    OutboxEvent.payload["complaint_id"].astext == str(complaint_id),
                )
                .order_by(OutboxEvent.created_at.desc())
                .limit(1)
            )
        assert found is not None, event_type
        return found

    def outbox(self, event_id: UUID) -> OutboxEvent:
        with self.factory() as session:
            return session.get_one(OutboxEvent, event_id)

    def receipts(self, event_id: UUID) -> int:
        with self.factory() as session:
            return (
                session.scalar(
                    select(func.count())
                    .select_from(EventReceipt)
                    .where(
                        EventReceipt.event_id == event_id,
                        EventReceipt.consumer == RECEIPT_CONSUMER,
                    )
                )
                or 0
            )

    def run(self, complaint_id: UUID) -> WorkflowRun | None:
        with self.factory() as session:
            return session.scalars(
                select(WorkflowRun).where(
                    WorkflowRun.complaint_id == complaint_id, WorkflowRun.run_number == 1
                )
            ).one_or_none()

    def lease_owner(self, run_id: UUID) -> str | None:
        with self.factory() as session:
            return session.scalar(select(WorkflowLease.owner).where(WorkflowLease.id == run_id))

    def work_orders(self, complaint_id: UUID) -> int:
        with self.factory() as session:
            return (
                session.scalar(
                    select(func.count())
                    .select_from(WorkOrder)
                    .where(WorkOrder.complaint_id == complaint_id)
                )
                or 0
            )

    def assignment_reviews(self, complaint_id: UUID) -> list[ApprovalRequest]:
        with self.factory() as session:
            return list(
                session.scalars(
                    select(ApprovalRequest)
                    .where(
                        ApprovalRequest.complaint_id == complaint_id,
                        ApprovalRequest.approval_type == ApprovalType.ASSIGNMENT_REVIEW,
                    )
                    .order_by(ApprovalRequest.version)
                ).all()
            )

    def waits(self, complaint_id: UUID, status: S, key: str, timeout: float = 60) -> WorkflowRun:
        """Until the run waits with this status, and its key starts with ``key``."""

        def check() -> WorkflowRun | None:
            run = self.run(complaint_id)
            if (
                run is not None
                and run.execution_status is status
                and (run.waiting_for or "").startswith(key)
            ):
                return run
            return None

        return self.wait_until(check, f"run waits for {key} ({status})", timeout)

    def age(self, run_id: UUID) -> None:
        """As if the run had been quiet for long, and its lease had run out."""
        with self.factory.begin() as session:
            session.execute(
                update(WorkflowRun)
                .where(WorkflowRun.id == run_id)
                .values(updated_at=datetime(2001, 1, 1, tzinfo=UTC))
            )
            session.execute(
                update(WorkflowLease)
                .where(WorkflowLease.id == run_id, WorkflowLease.owner.is_not(None))
                .values(lease_until=datetime(2001, 1, 1, tzinfo=UTC))
            )

    # --- The complaint --------------------------------------------------------------------

    def created(self) -> UUID:
        """A new complaint whose run waits for the admin's review."""
        complaint_id = self.work.intake.create(confirm_not_duplicate=True).complaint_id
        self.waits(complaint_id, S.WAITING_FOR_HUMAN, "review:")
        return complaint_id

    def approve(self, complaint_id: UUID) -> UUID:
        """The ID of the ``ComplaintApproved`` event."""
        self.work.intake.decide(ApproveComplaint, complaint_id)
        return self.event_id(complaint_id, "ComplaintApproved")

    def waits_for_assignment(self, complaint_id: UUID, timeout: float = 60) -> WorkflowRun:
        seen: list[WorkflowRun | None] = [None]

        def check() -> WorkflowRun | None:
            run = seen[0] = self.run(complaint_id)
            if (
                run is not None
                and run.execution_status is S.WAITING_FOR_HUMAN
                and run.current_stage == "assignment_review"
            ):
                return run
            return None

        try:
            return self.wait_until(check, "run waits for the assignment review", timeout)
        except AssertionError as error:
            last = seen[0]
            state = (
                "no run"
                if last is None
                else f"{last.execution_status} {last.current_stage} {last.waiting_for} "
                f"error={last.last_error_code} recover_count={last.recover_count}"
            )
            raise AssertionError(f"last seen run: {state}\n{error}") from None


@pytest.fixture
def proof(session_factory: Factory, db_settings: Settings, tmp_path: Path) -> Iterator[Proof]:
    world = build_world(session_factory)
    # The world's own events were not made by use cases; the dispatcher leaves them alone.
    with session_factory.begin() as session:
        session.execute(
            update(OutboxEvent)
            .where(
                OutboxEvent.organization_id == world.organization_id,
                OutboxEvent.status == OutboxStatus.PENDING,
            )
            .values(status=OutboxStatus.DISPATCHED, dispatched_at=func.now())
        )
    work = Work(make_intake(session_factory, world))
    prefix = f"proof-{uuid4().hex[:12]}:"
    proof = Proof(session_factory, db_settings, work, prefix, tmp_path)
    try:
        yield proof
    finally:
        proof.kill_all()
        proof.client.close()
        for name in proof.redis.scan_iter(f"{prefix}*"):
            proof.redis.delete(name)
        proof.redis.close()
