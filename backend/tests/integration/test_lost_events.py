"""Redis has lost its messages (ADR 0016). Before, a complaint whose approval was in one of them
stayed "approved" for ever, and no alert spoke: its run waits for a person, who has decided long
ago."""

from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path
from uuid import UUID

import pytest

from app.common.types import OutboxStatus
from app.domain.complaints.enums import ComplaintStatus
from app.infrastructure.execution.recovery import LOST_AFTER, resend_lost_events
from app.workers.workflow import LIFECYCLE_EVENTS
from tests.integration.servers import Server, new_server

pytestmark = pytest.mark.integration
C = ComplaintStatus
SECOND = timedelta(seconds=1)


@pytest.fixture(scope="module")
def server(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Server]:
    """It looks at all organizations, so it has a database of its own."""
    folder: Path = tmp_path_factory.mktemp("server")
    with new_server(folder) as server:
        yield server


def _lost(server: Server, complaint_id: UUID, age: timedelta) -> None:
    """The dispatcher has sent the approval, and then its message was gone."""
    server.sql(
        "UPDATE outbox_events SET status = 'dispatched', dispatched_at = now() - :age"
        " WHERE event_type = 'ComplaintApproved' AND payload->>'complaint_id' = :id",
        id=str(complaint_id),
        age=age,
    )


def _approved(server: Server, age: timedelta) -> UUID:
    from app.application.reviews.complaint_decisions import ApproveComplaint

    complaint_id = server.mail.intake.create(confirm_not_duplicate=True).complaint_id
    server.work()
    server.mail.intake.decide(ApproveComplaint, complaint_id)
    _lost(server, complaint_id, age)
    return complaint_id


def _status(server: Server, complaint_id: UUID) -> ComplaintStatus:
    return server.mail.complaint_status(complaint_id)


def test_a_lost_decision_comes_again_by_itself(server: Server) -> None:
    complaint_id = _approved(server, LOST_AFTER - 10 * SECOND)
    # A worker may still have it.
    server.regular_jobs()
    assert _status(server, complaint_id) is C.APPROVED

    _lost(server, complaint_id, LOST_AFTER + SECOND)
    server.regular_jobs()
    assert _status(server, complaint_id) is C.PENDING_ASSIGNMENT_APPROVAL
    # That is all of it.
    server.sql("UPDATE outbox_events SET dispatched_at = dispatched_at - interval '1 hour'")
    assert resend_lost_events(server.factory, LIFECYCLE_EVENTS) == 0


def test_every_event_of_the_workflow_leaves_a_receipt(server: Server) -> None:
    """Also when no run waits for it. Otherwise it would come again every half hour."""
    complaint_id = server.mail.at(C.PENDING_ADMIN_REVIEW)
    server.work()
    server.mail.intake.create(confirm_not_duplicate=True)
    finished = server.mail.completed()
    server.work()
    assert {_status(server, complaint_id), _status(server, finished)} == {
        C.PENDING_ADMIN_REVIEW,
        C.COMPLETED,
    }
    # Some of these were handled by the test itself, and not by a worker.
    server.sql("UPDATE outbox_events SET status = 'pending', dispatched_at = NULL")
    server.work()

    without = server.sql(
        "SELECT DISTINCT event_type FROM outbox_events e WHERE status = 'dispatched'"
        " AND event_type = ANY(:types)"
        " AND NOT EXISTS (SELECT 1 FROM event_receipts r WHERE r.event_id = e.id)",
        types=list(LIFECYCLE_EVENTS),
    )
    assert without == []


def test_what_a_person_has_to_decide_is_left_alone(server: Server) -> None:
    given_up = _approved(server, LOST_AFTER + SECOND)
    server.sql(
        "INSERT INTO task_failures (id, task_name, failure_key, reference, error_class, attempts,"
        " status) SELECT gen_random_uuid(), 'x', 'x', jsonb_build_object('event_id', id::text),"
        " 'X', 1, 'open' FROM outbox_events WHERE event_type = 'ComplaintApproved'"
        " AND payload->>'complaint_id' = :id",
        id=str(given_up),
    )
    very_old = _approved(server, timedelta(days=8))

    assert resend_lost_events(server.factory, LIFECYCLE_EVENTS) == 0
    assert {_status(server, one) for one in (given_up, very_old)} == {C.APPROVED}
    assert server.sql(
        "SELECT DISTINCT status FROM outbox_events WHERE event_type = 'ComplaintApproved'"
        " AND payload->>'complaint_id' = ANY(:ids)",
        ids=[str(given_up), str(very_old)],
    ) == [(OutboxStatus.DISPATCHED.value,)]


def test_it_reads_the_big_table_through_its_index(server: Server) -> None:
    with server.engine.connect() as connection:
        connection.exec_driver_sql("SET enable_seqscan = off")
        plan = "\n".join(
            row[0]
            for row in connection.exec_driver_sql(
                "EXPLAIN SELECT id FROM outbox_events WHERE status = 'dispatched'"
                " AND dispatched_at < now() AND dispatched_at >= now() - interval '7 days'"
            )
        )
    assert "ix_outbox_events_dispatched" in plan
