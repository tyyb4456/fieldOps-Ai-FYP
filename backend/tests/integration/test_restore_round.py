"""Everything is lost, and comes back from a backup (Doc 12 Phase 12, task 12; ADR 0016).

The backup is made while a lot is open. After it, the app goes on for some hours, and people hear of
that. Then the database, the files and Redis are gone.
"""

from datetime import timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from redis import Redis
from sqlalchemy.exc import DBAPIError

from app.commands.__main__ import run
from app.domain.complaints.enums import ComplaintStatus, Severity
from app.domain.notifications.enums import EmailStatus, NotificationType
from app.domain.organizations.enums import Role
from app.domain.work_orders.enums import CompletionOutcome
from tests.images import pdf, photo
from tests.integration.servers import (
    Server,
    another_server,
    empty_place,
    everything_is_lost,
    new_server,
    own_redis,
)
from tests.integration.test_imports import SKILLS, Imports
from tests.integration.test_intake import key
from tests.integration.test_knowledge_text import _path, _published

pytestmark = pytest.mark.integration
C = ComplaintStatus
N = NotificationType
ADMIN, CUSTOMER, TECHNICIAN = Role.ADMIN, Role.CUSTOMER, Role.TECHNICIAN


@pytest.fixture
def redis_client() -> Any:
    with own_redis() as client:
        yield client


def _ok(response: Any) -> Any:
    assert response.is_success, response.text
    return response.json()


def _command(server_or_settings: Any, *arguments: str) -> None:
    settings = getattr(server_or_settings, "settings", server_or_settings)
    assert run(arguments, settings=settings) == 0


def _subjects(server: Server) -> list[tuple[str, str]]:
    return sorted((one.to, one.subject) for one in server.post.delivered.values())


def _status(server: Server, complaint_id: UUID) -> str:
    shown: str = _ok(server.http(ADMIN, f"/complaints/{complaint_id}"))["status"]
    return shown


def _new_person(server: Server) -> UUID:
    user_id = uuid4()
    server.sql(
        "INSERT INTO users (id, email, display_name, status)"
        " VALUES (:id, :email, 'New Person', 'invited')",
        id=user_id,
        email=f"{user_id.hex}@example.test",
    )
    server.sql(
        "INSERT INTO organization_members (id, organization_id, user_id, role, status, version)"
        " VALUES (gen_random_uuid(), :organization, :id, 'admin', 'invited', 1)",
        organization=server.world.organization_id,
        id=user_id,
    )
    return user_id


def test_everything_is_lost_and_comes_back(
    tmp_path: Path, redis_client: "Redis", capsys: pytest.CaptureFixture[str]
) -> None:
    with new_server(tmp_path) as before:
        mail, http = before.mail, before.http
        _command(before, "backup", "new-key", "--to", str(before.settings.backup_key_file))

        # --- What is there at the moment of the backup ---
        # A document that people search in.
        document = _published(before.knowledge)
        # It waits for an admin, and has a photo and a PDF.
        waiting = mail.intake.create(confirm_not_duplicate=True, severity=Severity.MINOR)
        shown = photo(turned=True)
        picture = _ok(before.files.to_complaint(waiting.complaint_id, content=shown))["id"]
        invoice = _ok(
            before.files.to_complaint(waiting.complaint_id, content=pdf(), name="invoice.pdf")
        )["id"]
        # The customer was asked "Is it fixed?" some days ago.
        asked = mail.at(C.AWAITING_CUSTOMER_CONFIRMATION)
        before.work()
        mail.asked_ago(asked, timedelta(days=4))
        content = before.files.content(ADMIN, picture).content
        # An import that was checked.
        imports = Imports(http, before.factory, before.services)
        confirmed = imports.checked(SKILLS)
        # The approval is with a worker, which has not begun.
        with_a_worker = mail.intake.create(confirm_not_duplicate=True).complaint_id
        before.work()
        review = _ok(http(ADMIN, f"/complaints/{with_a_worker}"))["pending_reviews"][0]
        _ok(
            http(
                ADMIN,
                f"/reviews/{review['review_id']}/decision",
                {"decision": "approve", "expected_version": 1},
            )
        )
        before.sql(
            "UPDATE outbox_events SET status = 'dispatched', dispatched_at = now()"
            " WHERE status = 'pending' AND event_type = 'ComplaintApproved'"
        )
        # An invitation that is about to be sent.
        invited = _new_person(before)
        _ok(http(ADMIN, "/admin/invitations", {"user_ids": [str(invited)]}))

        # From here on no worker does anything. An admin has just confirmed the import.
        assert imports.commit(confirmed).status_code == 202

        _command(before, "backup")
        assert before.clerk.sent == []
        sent_until_then = len(before.post.delivered)

        # --- The hours that will be lost ---
        # The worker gets to it.
        before.sql(
            "UPDATE outbox_events SET status = 'pending', dispatched_at = NULL"
            " WHERE event_type = 'ComplaintApproved' AND payload->>'complaint_id' = :id",
            id=str(with_a_worker),
        )
        before.work()
        before.regular_jobs()
        assert _status(before, with_a_worker) == C.PENDING_ASSIGNMENT_APPROVAL
        (invitation,) = before.clerk.sent
        assert imports.shown(confirmed)["status"] == "completed"
        # The person has used it, so Clerk no longer shows it as open.
        before.clerk.invitations.clear()
        lost = _ok(
            http(
                CUSTOMER, "/complaints", {"description": "The door.", "confirm_not_duplicate": True}
            )
        )
        before.work()
        # Otherwise this test proves nothing.
        assert [one.status for one in mail.emails(N.CONFIRMATION_REMINDER)] == [EmailStatus.SENT]
        assert len(before.post.delivered) > sent_until_then
        heard = _subjects(before)
        # A message for a worker, about something that the backup does not know.
        redis_client.lpush("workflow", "made up")

        everything_is_lost(before)

        with empty_place(before) as settings:
            # --- The way back ---
            assert run(["restore", "newest"], settings=settings) == 1
            assert "Redis is not empty" in capsys.readouterr().err
            _command(settings, "restore", "newest", "--empty-redis")
            assert "0 are missing" in capsys.readouterr().out
            assert redis_client.dbsize() == 0

            with another_server(before, settings) as after:
                http = after.http
                # The hourly jobs have not come yet: ``finish`` has to think of them.
                after.work()
                # What waits, waits. Nobody hears anything twice.
                assert _subjects(after) == heard
                with after.working():
                    _command(settings, "restore", "finish", "--wait", "60")
                after.regular_jobs()
                assert _subjects(after) == heard
                assert after.clerk.sent == [invitation]

                # --- The app works ---
                for role in Role:
                    assert _ok(http(role, "/me"))["user"]["id"]
                assert after.files.content(ADMIN, picture).content == content
                preview = after.files.content(CUSTOMER, picture, preview=True)
                assert preview.status_code == 200
                assert after.files.content(ADMIN, invoice).status_code == 200
                found = _ok(http(TECHNICIAN, "/knowledge/search", {"query": "What does E7 mean?"}))
                assert found["items"][0]["version_id"] == document["version_id"]
                opened = http(TECHNICIAN, _path(document, "/file"))
                assert opened.content.startswith(b"%PDF-")

                # The one that waited for a person goes on to its end.
                assert _status(after, waiting.complaint_id) == C.PENDING_ADMIN_REVIEW
                to_the_end(after, waiting.complaint_id)
                assert _status(after, waiting.complaint_id) == C.COMPLETED
                # The one whose event was lost in Redis has gone on by itself.
                assert _status(after, with_a_worker) == C.PENDING_ASSIGNMENT_APPROVAL

                # The import was applied once in the data that came back.
                imports = Imports(http, after.factory, after.services)
                assert imports.shown(confirmed)["status"] == "completed"
                assert imports.counts(confirmed, "create", "error") == {"create": 3, "error": 0}
                codes = "SELECT count(*) FROM skill_catalog WHERE code IN ('S-1', 'S-2', 'S-3')"
                assert after.sql(codes) == [(3,)]

                # No number a second time: the customer has the old one in an email.
                new = _ok(
                    http(
                        CUSTOMER,
                        "/complaints",
                        {"description": "The window.", "confirm_not_duplicate": True},
                    )
                )
                assert _number(new) > _number(lost)

                # The admins see what may have been sent, and can send it again.
                people = _ok(http(ADMIN, "/admin/invitations?status=failed"))["items"]
                assert [(one["user_id"], one["problem"]) for one in people] == [
                    (str(invited), "unclear")
                ]
                failed = _ok(http(ADMIN, "/admin/emails/failed"))["items"]
                assert failed and {one["problem"] for one in failed} == {"unclear"}
                count = len(after.post.delivered)
                (reminder,) = [one for one in failed if one["type"] == N.CONFIRMATION_REMINDER]
                again = f"/admin/emails/{reminder['email_id']}/send-again"
                _ok(http(ADMIN, again, {}, key=key()))
                after.work()
                assert len(after.post.delivered) == count + 1

                # The audit is protected, and says what has happened.
                for attack in (
                    "UPDATE audit_events SET action = 'x'",
                    "DELETE FROM audit_events",
                    "TRUNCATE audit_events",
                ):
                    with pytest.raises(DBAPIError, match="cannot be changed or deleted"):
                        after.sql(attack)
                assert after.sql(
                    "SELECT count(*) FROM audit_events WHERE action = 'backup.restored'"
                ) == [(1,)]


def _number(created: Any) -> int:
    return int(created["display_reference"].rpartition("-")[2])


def to_the_end(server: Server, complaint_id: UUID) -> None:
    http, mail = server.http, server.mail

    def decide(address: str = "decision", **body: Any) -> None:
        (waiting,) = _ok(http(ADMIN, f"/complaints/{complaint_id}"))["pending_reviews"]
        review = f"/reviews/{waiting['review_id']}"
        body["expected_version"] = _ok(http(ADMIN, review))["version"]
        _ok(http(ADMIN, f"{review}/{address}", body))
        server.work()

    decide(decision="approve")
    decide("assignment-decision", decision="approve", technician_id=str(mail.technician_id))
    job = f"/work-orders/{mail.order(complaint_id).id}"
    version = _ok(http(TECHNICIAN, job))["version"]
    _ok(http(TECHNICIAN, f"{job}/start", {"expected_version": version}))
    report = {
        "work_performed": ["Cleaned the line."],
        "observations": ["It drains."],
        "parts_used": [],
        "outcome": "fixed",
        "expected_version": _ok(http(TECHNICIAN, job))["version"],
    }
    _ok(http(TECHNICIAN, f"{job}/completion", report))
    server.work()
    decide(decision="approve")
    mail.confirm(complaint_id, CompletionOutcome.FIXED)
    server.work()
