"""The exit criterion of Phase 8, the whole way over HTTP (Doc 12 Phase 8, ADR 0012, Part D).

An admin opens a general chat, asks an operational question and gets the records, then asks for an
action in the same chat, without opening the chat of the complaint. The click of the card does it,
and it is validated and audited as on the screen. Only the model follows a script.
"""

import json
from typing import Any
from uuid import UUID

import pytest
from fastapi import FastAPI
from langchain_core.messages import ToolMessage
from sqlalchemy import select

from app.ai.agents.admin import ADMIN
from app.ai.agents.customer import CUSTOMER
from app.ai.ports import ChatModels
from app.ai.services.responder import AgentResponder
from app.application.operations.queries import ListUnassignedComplaints
from app.common.types import ActionSource
from app.domain.complaints.enums import ComplaintStatus
from app.domain.conversations.enums import ConversationScope
from app.domain.organizations.enums import Role
from app.domain.work_orders.enums import WorkOrderStatus
from app.infrastructure.database.models import AgentRun, AuditEvent, OutboxEvent, ToolExecution
from app.infrastructure.llm.models import is_unavailable
from app.infrastructure.runs import RunPool
from devtools.fake_model import Call, FakeChatModel
from tests.integration.signin import error_code
from tests.integration.test_admin_assignments import Desk
from tests.integration.test_agent_runs import NO_LIMITS
from tests.integration.test_closing import Closing
from tests.integration.test_intake import Http, make_intake
from tests.integration.world import World

pytestmark = pytest.mark.integration


@pytest.fixture
def desk(session_factory: Any, org_a: World) -> Desk:
    return Desk(Closing(make_intake(session_factory, org_a)))


def test_an_admin_asks_and_acts_in_a_general_chat(desk: Desk, signed_in_app: FastAPI) -> None:
    http = Http(signed_in_app, desk.chats.world)
    waiting = desk.play.approved()
    reference = desk.reference(waiting)
    technician = str(desk.play.technician_id)
    model = FakeChatModel(
        turns=[
            [Call("list_unassigned_complaints")],
            [f"{reference} has no technician yet."],
            [
                Call(
                    "record_assignment_decision",
                    json.dumps(
                        {"reference": reference, "decision": "approve", "technician_id": technician}
                    ),
                )
            ],
            ["The card waits in this chat. Only its button assigns the technician."],
        ]
    )
    responder = AgentResponder(
        desk.uow,
        desk.directory,
        ChatModels(main=model, is_unavailable=is_unavailable),
        [CUSTOMER, ADMIN],
        NO_LIMITS,
    )
    pool = RunPool(desk.session_factory, responder)
    pool.start()
    try:
        signed_in_app.state.runs = pool
        opened = http(Role.ADMIN, "/conversations", {"scope": "general"})
        assert opened.status_code in (200, 201), opened.text
        chat = opened.json()["conversation_id"]
        messages = f"/conversations/{chat}/messages"

        asked = http(Role.ADMIN, messages, {"message": "Which complaints have no technician?"})
        # The answer is streamed, and what the model got are the records.
        assert asked.text.count("event: message_completed") == 1
        said = http(Role.ADMIN, messages).json()["items"]
        assert [one["content"] for one in said if one["type"] == "assistant"] == [
            f"{reference} has no technician yet."
        ]
        (listed,) = [
            json.loads(one.text)
            for one in model.heard[1]
            if isinstance(one, ToolMessage) and one.name == "list_unassigned_complaints"
        ]
        records = ListUnassignedComplaints(desk.uow).execute(desk.admin, limit=10)
        assert [one["reference"] for one in listed["complaints"]] == [
            one.reference for one in records
        ]
        before = desk.state(waiting)

        ordered = http(Role.ADMIN, messages, {"message": f"Assign {reference} to the technician."})
        assert ordered.text.count("event: message_completed") == 1
    finally:
        pool.stop()

    # Before the click nothing has changed.
    assert desk.state(waiting) == before
    with desk.session_factory() as session:
        used = session.scalars(
            select(ToolExecution.tool_name)
            .join(AgentRun, AgentRun.id == ToolExecution.run_id)
            .where(AgentRun.conversation_id == UUID(chat))
            .order_by(ToolExecution.created_at)
        )
        assert list(used) == ["list_unassigned_complaints", "record_assignment_decision"]
    items = http(Role.ADMIN, f"{messages}?limit=100").json()["items"]
    (action,) = [one["card"]["action"] for one in items if one["type"] == "card"]
    assert (action["kind"], action["complaint_reference"]) == ("decide_review", reference)
    assert action["technician"]["id"] == technician

    # Validated: a stale version, a customer and a technician change nothing.
    address = f"/conversations/{chat}/actions/{action['id']}/confirm"
    assert error_code(http(Role.ADMIN, address, {"expected_version": 99})) == (
        409,
        "STALE_VERSION",
    )
    for role in (Role.CUSTOMER, Role.TECHNICIAN):
        assert http(role, address, {"expected_version": action["version"]}).status_code == 404
    assert desk.state(waiting) == before

    done = http(Role.ADMIN, address, {"expected_version": action["version"]})
    assert done.status_code == 200, done.text
    assert (done.json()["state"], done.json()["effect"]) == ("done", "approved")
    assert desk.play.status(waiting) == (ComplaintStatus.ASSIGNED, WorkOrderStatus.ASSIGNED)

    # Auditable: who decided, through which way, and the event for the workflow.
    with desk.session_factory() as session:
        audit: Any = session.scalars(
            select(AuditEvent).where(
                AuditEvent.organization_id == desk.chats.world.organization_id,
                AuditEvent.action == "assignment.approved",
                AuditEvent.resource_id == waiting,
            )
        ).one()
        events = session.scalars(
            select(OutboxEvent.event_type).where(
                OutboxEvent.payload["complaint_id"].astext == str(waiting)
            )
        ).all()
    assert (audit.actor_id, audit.source) == (desk.admin.user_id, ActionSource.API)
    assert "AssignmentConfirmed" in events
    # The admin never opened the chat of the complaint.
    chats = http(Role.ADMIN, "/conversations?area=admin").json()["items"]
    assert [one["scope"] for one in chats] == [ConversationScope.GENERAL.value]
