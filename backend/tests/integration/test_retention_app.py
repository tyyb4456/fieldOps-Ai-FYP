"""The app after the words and files of old complaints are gone (ADR 0016): everything that could be
opened can still be opened, by everybody, and the numbers are the same."""

import json
import re
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest

from app.domain.organizations.enums import Role
from app.domain.retention.rules import Kind
from tests.integration.servers import Server, new_server, own_redis
from tests.integration.test_erasure import Life, _finish_all, live, ok
from tests.integration.test_restore_round import to_the_end

pytestmark = pytest.mark.integration
ADMIN, CUSTOMER, TECHNICIAN = Role.ADMIN, Role.CUSTOMER, Role.TECHNICIAN


def _addresses(server: Server, complaint_id: UUID) -> list[str]:
    """Every address that can be read, with the records of this complaint."""
    ids: dict[str, Any] = {"complaint_id": complaint_id}
    for name, question in {
        "work_order_id": "SELECT id FROM work_orders WHERE complaint_id = :id",
        "review_id": "SELECT id FROM approval_requests WHERE complaint_id = :id",
        "request_id": "SELECT id FROM information_requests WHERE complaint_id = :id",
        "report_id": "SELECT id FROM completion_reports WHERE complaint_id = :id",
        "technician_id": "SELECT id FROM technician_profiles",
        "customer_id": "SELECT id FROM customer_accounts",
        "asset_id": "SELECT id FROM assets",
    }.items():
        values = {"id": complaint_id} if ":id" in question else {}
        rows = server.sql(f"{question} LIMIT 1", **values)
        ids[name] = rows[0][0] if rows else None
    found = []
    for path, methods in server.app.openapi()["paths"].items():
        names = re.findall(r"{(\w+)}", path)
        if "get" in methods and all(ids.get(name) is not None for name in names):
            found.append(path.removeprefix("/api/v1").format(**ids))
    return [one for one in found if not one.startswith("/health")]


def _statuses(server: Server, addresses: list[str]) -> dict[tuple[str, str], int]:
    return {
        (role.value, address): server.http(role, address).status_code
        for role in Role
        for address in addresses
    }


def test_everything_can_still_be_opened(tmp_path: Path) -> None:
    with own_redis() as limits, new_server(tmp_path) as server:
        _finish_all(server)
        life = Life(server)
        old = live(life)
        # And one that is fixed, with a report for the customer.
        fixed = server.mail.intake.create(confirm_not_duplicate=True).complaint_id
        server.work()
        to_the_end(server, fixed)
        for complaint_id in (old, fixed):
            server.sql(
                "UPDATE complaints SET status_changed_at = now() - interval '25 months',"
                " completed_at = completed_at - interval '25 months',"
                " cancelled_at = cancelled_at - interval '25 months',"
                " created_at = now() - interval '26 months' WHERE id = :id",
                id=complaint_id,
            )
        server.sql("UPDATE organizations SET created_at = now() - interval '5 years'")
        server.sql("UPDATE conversations SET last_activity_at = now() - interval '40 days'")
        # Somebody works on this one.
        going_on = server.mail.intake.create(confirm_not_duplicate=True)
        server.work()
        numbers = ok(server.http(ADMIN, "/admin/complaints/statistics?days=90"))
        report = ok(server.http(CUSTOMER, f"/complaints/{fixed}/reports"))["items"]
        addresses = sorted({*_addresses(server, old), *_addresses(server, fixed)})
        assert len(addresses) > 40
        # It asks more in a minute than a person may.
        limits.flushdb()
        before = _statuses(server, addresses)

        by_age = server.services.old_data
        look = by_age.show()
        assert (look.due[Kind.COMPLAINTS], look.due[Kind.CHATS]) == (2, 2)
        by_age.switch_on(total=look.total)
        by_age.run()

        limits.flushdb()
        assert _statuses(server, addresses) == before
        assert {status for status in before.values() if status >= 500} == set()
        for role in (CUSTOMER, ADMIN, TECHNICIAN):
            limits.flushdb()
            shown = ok(server.http(role, f"/complaints/{old}"))
            assert (shown["description"], shown["notes"]) == ("", [])
            assert shown["content_deleted_at"] is not None
            assert ok(server.http(role, f"/complaints/{old}/files"))["items"] == []
            answers = [server.http(role, one) for one in addresses if "." not in one]
            said = json.dumps([one.json() for one in answers])
            words = [mark for mark in life.typed if mark in said]
            # Only the report, which has no name in it.
            assert all(life.typed[mark] == "technician" for mark in words)
        listed = ok(server.http(ADMIN, "/complaints?q=FO-"))["items"]
        assert {str(old), str(fixed)} <= {one["complaint_id"] for one in listed}

        # The numbers are the same, and the customer can still read what was done.
        assert ok(server.http(ADMIN, "/admin/complaints/statistics?days=90")) == numbers
        again = ok(server.http(CUSTOMER, f"/complaints/{fixed}/reports"))["items"]
        assert [one["work_performed"] for one in again] == [one["work_performed"] for one in report]
        assert again[0]["work_performed"] == ["Cleaned the line."]
        # The open one goes on to its end, and a new chat about the old one is possible.
        to_the_end(server, going_on.complaint_id)
        new = {"area": "admin", "scope": "complaint", "complaint_id": str(old)}
        ok(server.http(ADMIN, "/conversations", new))
        # The old problem can be reported again.
        follow_up = {
            "description": "It drips again.",
            "follow_up_of_complaint_id": str(fixed),
            "confirm_not_duplicate": True,
        }
        ok(server.http(CUSTOMER, "/complaints", follow_up))
        assert by_age.show().due[Kind.COMPLAINTS] == 0
