"""The exit check of Phase 4.5 (Doc 12): a new organization is made ready without the database.

One admin of an organization that the bootstrap command made does everything through the API:
imports, the same files again, invitations, the first sign-in of the invited people, the setup
status, and a complaint whose assignment review lists the imported technician as eligible.
Other roles and organizations cannot use any of it.
"""

from typing import Any
from uuid import uuid4

import pytest
from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings
from app.domain.organizations.enums import Role
from app.infrastructure.database.models import Organization
from app.infrastructure.outbox.dispatcher import OutboxDispatcher
from app.workers.jobs import Services, direct_handlers
from app.workers.workflow import direct_workflow_handlers
from tests.integration.signin import FakeClerk, call
from tests.integration.test_commands import Bootstrap
from tests.integration.test_imports import everything
from tests.integration.workflows import runtime_for
from tests.integration.world import World

pytestmark = pytest.mark.integration
Factory = sessionmaker[Session]


class Fresh:
    """The bootstrapped organization, and the people who sign in to it."""

    def __init__(
        self,
        bootstrap: Bootstrap,
        app: FastAPI,
        clerk: FakeClerk,
        session_factory: Factory,
        settings: Settings,
    ) -> None:
        self.bootstrap, self.app, self.clerk = bootstrap, app, clerk
        self.session_factory = session_factory
        self.services = Services.build(settings, session_factory=session_factory, provider=clerk)
        assert bootstrap.create() == 0
        with session_factory() as session:
            self.organization_id = session.scalars(
                select(Organization.id).where(Organization.name == bootstrap.name)
            ).one()
        self.admin = "user_fresh_admin"
        clerk.emails[self.admin] = bootstrap.email

    def http(
        self,
        who: str,
        path: str,
        body: dict[str, Any] | None = None,
        *,
        method: str | None = None,
        expected: int | None = None,
        **options: Any,
    ) -> Any:
        verb = method or ("GET" if body is None and "files" not in options else "POST")
        headers = {"Idempotency-Key": uuid4().hex} if verb == "POST" else None
        response = call(
            self.app,
            who,
            f"/api/v1{path}",
            method=verb,
            organization_id=self.organization_id,
            json=body,
            headers=headers,
            **options,
        )
        if expected is not None:
            assert response.status_code == expected, response.json()
        return response

    def work(self) -> None:
        """What the dispatcher, the workers, and the workflow do, until nothing waits."""
        workflow = direct_workflow_handlers(runtime_for(self.session_factory))
        handlers = workflow | direct_handlers(self.services)
        dispatcher = OutboxDispatcher(self.session_factory, handlers, self.organization_id)
        for _ in range(10):
            if not dispatcher.run_once().dispatched:
                return

    def imported(self, kind: str, content: bytes) -> dict[str, Any]:
        files = {"file": (f"{kind}.csv", content, "text/csv")}
        sent = self.http(self.admin, "/admin/imports", data={"type": kind}, files=files)
        assert sent.status_code == 201, sent.json()
        import_id = sent.json()["import_id"]
        self.work()
        shown: dict[str, Any] = self.http(self.admin, f"/admin/imports/{import_id}").json()
        return shown

    def apply(self, shown: dict[str, Any]) -> dict[str, Any]:
        path = f"/admin/imports/{shown['id']}"
        self.http(
            self.admin, f"{path}/commit", {"expected_version": shown["version"]}, expected=202
        )
        self.work()
        applied: dict[str, Any] = self.http(self.admin, path).json()
        return applied

    def status(self) -> dict[str, Any]:
        found: dict[str, Any] = self.http(self.admin, "/admin/setup/status", expected=200).json()
        return found

    def signs_in(self, email: str) -> dict[str, Any]:
        person = f"user_{uuid4().hex}"
        self.clerk.emails[person] = email
        me: dict[str, Any] = self.http(person, "/me", expected=200).json()
        me["clerk_user_id"] = person
        return me


@pytest.fixture
def fresh(
    db_settings: Settings, clerk: FakeClerk, session_factory: Factory, signed_in_app: FastAPI
) -> Fresh:
    bootstrap = Bootstrap(db_settings, clerk, session_factory)
    return Fresh(bootstrap, signed_in_app, clerk, session_factory, db_settings)


def test_a_new_organization_is_made_ready_without_the_database(fresh: Fresh, org_b: World) -> None:
    # The first admin of the bootstrap command signs in. The organization is empty.
    assert fresh.http(fresh.admin, "/me").json()["roles"] == ["admin"]
    assert fresh.status()["ready_for_assignments"] is False
    assert set(fresh.status()["counts"].values()) == {0}

    # Every setup file, in the load order: checked, shown with its changes, and applied.
    unique = uuid4().hex[:8]
    files = everything(unique)
    for kind, content in files.items():
        checked = fresh.imported(kind, content)
        assert checked["status"] == "validated", (kind, checked)
        assert checked["counts"]["error"] == 0, kind
        assert "commit" in checked["allowed_actions"], kind
        applied = fresh.apply(checked)
        assert (applied["status"], applied["counts"]["applied"]) == (
            "completed",
            content.count(b"\n") - 1,
        ), kind

    # The same files again change nothing.
    for kind, content in files.items():
        again = fresh.imported(kind, content)
        assert again["counts"]["unchanged"] == again["counts"]["total"], kind
        assert again["allowed_actions"] == ["cancel"], kind

    # Nobody was invited by the import. The admin invites everybody who can be.
    people = fresh.http(fresh.admin, "/admin/invitations?limit=100").json()["items"]
    waiting = [one for one in people if one["status"] == "not_invited"]
    assert {one["email"] for one in waiting} == {
        f"omar-{unique}@example.test",
        f"lena-{unique}@example.test",
    }
    body = {"user_ids": [one["user_id"] for one in waiting]}
    fresh.http(fresh.admin, "/admin/invitations", body, expected=202)
    fresh.work()
    assert {sent["email"] for sent in fresh.clerk.sent} >= {one["email"] for one in waiting}

    # Their first sign-in brings each of them to their own role.
    omar = fresh.signs_in(f"omar-{unique}@example.test")
    lena = fresh.signs_in(f"lena-{unique}@example.test")
    assert omar["roles"] == ["technician"]
    assert lena["roles"] == ["customer"]
    assert sorted(account["name"] for account in lena["customer_accounts"]) == [
        "Hill Hotel",
        "Lake Hotel",
    ]
    statuses = {
        one["email"]: one["status"]
        for one in fresh.http(fresh.admin, "/admin/invitations?limit=100").json()["items"]
    }
    assert statuses[f"omar-{unique}@example.test"] == "accepted"

    status = fresh.status()
    assert status["ready_for_assignments"] is True, status["issues"]
    assert "NO_TECHNICIAN_READY" not in {issue["code"] for issue in status["issues"]}

    # The customer reports a problem with imported equipment. After the approval, the review of
    # the assignment lists the imported technician as eligible, for the reasons of the rules.
    customer = lena["clerk_user_id"]
    assets = fresh.http(customer, "/me/assets").json()["items"]
    cold_room = next(one for one in assets if one["reference"] == "M-1")
    complaint = {
        "description": "The cold room is warm.",
        "asset_id": cold_room["id"],
        "confirm_not_duplicate": True,
    }
    created = fresh.http(customer, "/complaints", complaint, expected=201).json()
    complaint_id = created["complaint_id"]
    fresh.work()

    (review,) = fresh.http(fresh.admin, "/reviews/pending").json()["items"]
    decision = {"decision": "approve", "expected_version": review["version"]}
    fresh.http(fresh.admin, f"/reviews/{review['review_id']}/decision", decision, expected=200)
    fresh.work()

    (assignment,) = fresh.http(fresh.admin, "/reviews/pending").json()["items"]
    assert assignment["complaint_id"] == complaint_id
    details = fresh.http(fresh.admin, f"/reviews/{assignment['review_id']}", expected=200).json()
    (eligible,) = details["technicians"]["eligible"]
    assert eligible["name"] == "Omar Rauf"
    assert eligible["reasons"] == []
    assert eligible["region_matches"] is True
    assert {skill["code"] for skill in eligible["matched_skills"]} == {"COOL"}
    assert {skill["code"] for skill in eligible["preferred_skills"]} == {"POWER"}
    assert details["technicians"]["not_eligible"] == []

    # Other roles and other organizations cannot use any of it.
    for person in (customer, omar["clerk_user_id"]):
        for path in ("/admin/setup/status", "/admin/imports", "/admin/invitations"):
            assert fresh.http(person, path).status_code == 403, (person, path)
    stranger = org_b.clerk[Role.ADMIN]
    assert call(
        fresh.app,
        stranger,
        "/api/v1/admin/setup/status",
        organization_id=fresh.organization_id,
    ).status_code in (401, 403)
    seen = call(
        fresh.app, stranger, "/api/v1/admin/technicians", organization_id=org_b.organization_id
    )
    assert "Omar Rauf" not in {one["name"] for one in seen.json()["items"]}
