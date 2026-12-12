"""Transactions, concurrency, idempotency, and database error translation."""

import threading
from concurrent.futures import ThreadPoolExecutor
from uuid import UUID, uuid4

import pytest
from pydantic import SecretStr
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.application.context import ActorContext
from app.common.exceptions import (
    DuplicateResourceError,
    IdempotencyKeyReusedError,
    OperationInProgressError,
    ServiceUnavailableError,
    StaleVersionError,
)
from app.common.types import ActionSource, ActorType, OutboxStatus
from app.config import Settings
from app.domain.approvals.enums import DecisionOutcome
from app.domain.complaints.enums import ComplaintStatus
from app.domain.work_orders.enums import WorkOrderStatus
from app.infrastructure.database.engine import build_engine, build_session_factory
from app.infrastructure.database.models import (
    ApprovalDecision,
    ApprovalRequest,
    AuditEvent,
    Complaint,
    CustomerAccount,
    IdempotencyRecord,
    OutboxEvent,
    WorkflowRun,
    WorkOrder,
)
from app.infrastructure.database.unit_of_work import SqlUnitOfWork
from tests.integration.world import World

pytestmark = pytest.mark.integration
Factory = sessionmaker[Session]


def _write_everything(uow: SqlUnitOfWork, world: World) -> UUID:
    """A business change with its audit row, outbox row, and idempotency record."""
    uow.idempotency.begin(operation="account.create", key="k", request={"name": "New"})
    account = uow.repository(CustomerAccount).add(CustomerAccount(account_ref="NEW", name="New"))
    uow.audit.record(
        action="account.created",
        resource_type="customer_account",
        resource_id=account.id,
        changes={"id": account.id},
    )
    uow.outbox.add(
        event_type="AccountCreated",
        aggregate_type="customer_account",
        aggregate_id=account.id,
        payload={"customer_account_id": str(account.id)},
    )
    uow.idempotency.complete(
        operation="account.create", key="k", resource_id=account.id, result={"id": account.id}
    )
    return account.id


def _counts(factory: Factory, world: World) -> tuple[int, int, int, int]:
    with SqlUnitOfWork(factory, world.actor()) as uow:

        def count(statement: object) -> int:
            return uow.session.scalar(statement) or 0  # type: ignore[call-overload]

        rows = select(func.count())
        return (
            count(rows.where(CustomerAccount.account_ref == "NEW")),
            count(rows.where(AuditEvent.action == "account.created")),
            count(rows.where(OutboxEvent.event_type == "AccountCreated")),
            count(rows.where(IdempotencyRecord.operation == "account.create")),
        )


def test_commit_writes_everything(session_factory: Factory, org_a: World) -> None:
    with SqlUnitOfWork(session_factory, org_a.actor()) as uow:
        account_id = _write_everything(uow, org_a)
        uow.commit()

    assert _counts(session_factory, org_a) == (1, 1, 1, 1)
    with SqlUnitOfWork(session_factory, org_a.actor()) as uow:
        audit = uow.session.scalars(select(AuditEvent).filter_by(resource_id=account_id)).one()
        assert (audit.actor_id, audit.request_id) == (org_a.admin_id, "req_test")
        assert audit.changes == {"id": str(account_id)}
        event = uow.session.scalars(select(OutboxEvent).filter_by(aggregate_id=account_id)).one()
        assert (event.status, event.attempt_count) == (OutboxStatus.PENDING, 0)
        assert event.correlation_id == "req_test"


def test_an_error_rolls_everything_back(session_factory: Factory, org_a: World) -> None:
    with (
        pytest.raises(RuntimeError, match="boom"),
        SqlUnitOfWork(session_factory, org_a.actor()) as uow,
    ):
        _write_everything(uow, org_a)
        raise RuntimeError("boom")

    assert _counts(session_factory, org_a) == (0, 0, 0, 0)


def test_leaving_without_commit_rolls_back(session_factory: Factory, org_a: World) -> None:
    with SqlUnitOfWork(session_factory, org_a.actor()) as uow:
        _write_everything(uow, org_a)

    assert _counts(session_factory, org_a) == (0, 0, 0, 0)


def test_a_failed_constraint_rolls_back_earlier_writes(
    session_factory: Factory, org_a: World
) -> None:
    with (
        pytest.raises(DuplicateResourceError),
        SqlUnitOfWork(session_factory, org_a.actor()) as uow,
    ):
        _write_everything(uow, org_a)
        uow.repository(CustomerAccount).add(CustomerAccount(account_ref="NEW", name="Again"))

    assert _counts(session_factory, org_a) == (0, 0, 0, 0)


def test_a_stale_edit_is_refused(session_factory: Factory, org_a: World) -> None:
    complaint_id = org_a.ids[Complaint]
    with (
        pytest.raises(StaleVersionError),
        SqlUnitOfWork(session_factory, org_a.actor()) as slow,
    ):
        stale = slow.repository(Complaint).get(complaint_id)
        with SqlUnitOfWork(session_factory, org_a.actor()) as fast:
            fast.repository(Complaint).get(complaint_id).status = ComplaintStatus.APPROVED
            fast.commit()
        stale.status = ComplaintStatus.REJECTED
        slow.commit()

    with SqlUnitOfWork(session_factory, org_a.actor()) as uow:
        complaint = uow.repository(Complaint).get(complaint_id)
        assert (complaint.status, complaint.version) == (ComplaintStatus.APPROVED, 2)


# ------------------------------------------------------------- database rules


def test_a_request_has_at_most_one_decision(session_factory: Factory, org_a: World) -> None:
    with (
        pytest.raises(DuplicateResourceError),
        SqlUnitOfWork(session_factory, org_a.actor()) as uow,
    ):
        uow.repository(ApprovalDecision).add(
            ApprovalDecision(
                approval_request_id=org_a.ids[ApprovalRequest],
                outcome=DecisionOutcome.REJECTED,
                decided_by_user_id=org_a.admin_id,
            )
        )


def test_one_open_work_order_per_complaint(session_factory: Factory, org_a: World) -> None:
    def second() -> WorkOrder:
        return WorkOrder(complaint_id=org_a.ids[Complaint], reference="WO-2")

    with (
        pytest.raises(DuplicateResourceError),
        SqlUnitOfWork(session_factory, org_a.actor()) as uow,
    ):
        uow.repository(WorkOrder).add(second())

    with SqlUnitOfWork(session_factory, org_a.actor()) as uow:
        uow.repository(WorkOrder).get(org_a.ids[WorkOrder]).status = WorkOrderStatus.COMPLETED
        uow.repository(WorkOrder).add(second())
        uow.commit()


def test_run_numbers_are_unique_and_started_runs_have_a_graph_version(
    session_factory: Factory, org_a: World
) -> None:
    with (
        pytest.raises(DuplicateResourceError),
        SqlUnitOfWork(session_factory, org_a.actor()) as uow,
    ):
        uow.repository(WorkflowRun).add(
            WorkflowRun(complaint_id=org_a.ids[Complaint], run_number=1, run_kind="initial")
        )

    # A check violation is our bug, so it is not turned into a user error.
    with (
        pytest.raises(IntegrityError, match="started_run_has_graph_version"),
        SqlUnitOfWork(session_factory, org_a.actor()) as uow,
    ):
        uow.repository(WorkflowRun).get(org_a.ids[WorkflowRun]).execution_status = "running"  # type: ignore[assignment]
        uow.commit()


def test_the_database_refuses_unknown_statuses(session_factory: Factory, org_a: World) -> None:
    with (
        pytest.raises(IntegrityError, match="ck_complaints_status"),
        session_factory.begin() as session,
    ):
        session.execute(
            text("UPDATE complaints SET status = 'draft' WHERE id = :id"),
            {"id": org_a.ids[Complaint]},
        )


# ---------------------------------------------------------------- idempotency


def _create_account(factory: Factory, actor: ActorContext, key: str, name: str) -> UUID:
    request = {"name": name}
    with SqlUnitOfWork(factory, actor) as uow:
        done = uow.idempotency.begin(operation="account.create", key=key, request=request)
        if done is not None:
            assert done.resource_id is not None
            return done.resource_id
        account = uow.repository(CustomerAccount).add(
            CustomerAccount(account_ref=uuid4().hex, name=name)
        )
        uow.idempotency.complete(
            operation="account.create", key=key, resource_id=account.id, result={}
        )
        uow.commit()
        return account.id


def test_a_repeated_request_returns_the_first_result(
    session_factory: Factory, org_a: World
) -> None:
    first = _create_account(session_factory, org_a.actor(), "key-1", "Acme")

    assert _create_account(session_factory, org_a.actor(), "key-1", "Acme") == first
    with pytest.raises(IdempotencyKeyReusedError):
        _create_account(session_factory, org_a.actor(), "key-1", "Different")
    assert _create_account(session_factory, org_a.actor(), "key-2", "Acme") != first


def test_keys_are_separate_per_organization_and_actor(
    session_factory: Factory, org_a: World, org_b: World
) -> None:
    system = ActorContext(
        actor_type=ActorType.SYSTEM,
        organization_id=org_a.organization_id,
        source=ActionSource.WORKER,
    )
    results = {
        _create_account(session_factory, actor, "same", "Acme")
        for actor in (org_a.actor(), org_b.actor(), system)
    }
    assert len(results) == 3
    # System actors have no ID; the key must still be unique for them.
    assert _create_account(session_factory, system, "same", "Acme") in results


def test_concurrent_duplicates_run_once(session_factory: Factory, org_a: World) -> None:
    workers = 8
    barrier = threading.Barrier(workers)

    def submit(_: int) -> UUID:
        barrier.wait()
        return _create_account(session_factory, org_a.actor(), "race", "Racer")

    with ThreadPoolExecutor(workers) as pool:
        results = set(pool.map(submit, range(workers)))

    assert len(results) == 1
    with SqlUnitOfWork(session_factory, org_a.actor()) as uow:
        created = select(func.count()).where(CustomerAccount.name == "Racer")
        assert uow.session.scalar(created) == 1


def test_an_unfinished_key_is_reported(session_factory: Factory, org_a: World) -> None:
    with SqlUnitOfWork(session_factory, org_a.actor()) as uow:
        uow.idempotency.begin(operation="op", key="k", request={})
        uow.commit()

    with (
        pytest.raises(OperationInProgressError),
        SqlUnitOfWork(session_factory, org_a.actor()) as uow,
    ):
        uow.idempotency.begin(operation="op", key="k", request={})


# ------------------------------------------------------------ outage behaviour


def test_slow_statements_are_stopped(db_settings: Settings, org_a: World) -> None:
    engine = build_engine(db_settings.model_copy(update={"db_statement_timeout_ms": 200}))
    with (
        pytest.raises(ServiceUnavailableError),
        SqlUnitOfWork(build_session_factory(engine), org_a.actor()) as uow,
    ):
        uow.session.execute(text("SELECT pg_sleep(5)"))
    engine.dispose()


def test_an_unreachable_database_is_unavailable(org_a: World) -> None:
    settings = Settings(
        database_url=SecretStr("postgresql+psycopg://x:x@localhost:1/x"), _env_file=None
    )
    engine = build_engine(settings)
    with (
        pytest.raises(ServiceUnavailableError),
        SqlUnitOfWork(build_session_factory(engine), org_a.actor()) as uow,
    ):
        uow.repository(Complaint).find(uuid4())


def test_a_lost_connection_is_unavailable_and_the_pool_recovers(
    session_factory: Factory, org_a: World
) -> None:
    with (
        pytest.raises(ServiceUnavailableError),
        SqlUnitOfWork(session_factory, org_a.actor()) as uow,
    ):
        pid = uow.session.scalar(text("SELECT pg_backend_pid()"))
        with session_factory() as other:
            other.execute(text("SELECT pg_terminate_backend(:pid)"), {"pid": pid})
        uow.repository(Complaint).find(org_a.ids[Complaint])

    with SqlUnitOfWork(session_factory, org_a.actor()) as uow:
        assert uow.repository(Complaint).get(org_a.ids[Complaint])
