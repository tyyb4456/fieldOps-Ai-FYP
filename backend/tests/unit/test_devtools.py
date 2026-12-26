"""The tools for developers stay away from the application and from other databases."""

import json
from pathlib import Path

import pytest

from app.ai.agents.admin import ADMIN
from app.ai.agents.customer import CUSTOMER
from app.ai.agents.technician import TECHNICIAN
from app.domain.organizations.enums import Role
from app.main import app
from devtools.openapi import CONTRACT, document
from devtools.rehearsal import read_order
from devtools.try_it import DEMO_DATABASE, E2E_DATABASE, demo_database_url

APP = Path(__file__).resolve().parents[2] / "app"


def test_the_committed_contract_is_up_to_date() -> None:
    """If not: uv run python -m devtools.openapi, then npm run api-types in frontend/."""
    assert CONTRACT.read_text(encoding="utf-8") == document()


def test_the_application_does_not_know_the_tools() -> None:
    for path in APP.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        assert "devtools" not in text and "local-sign-in" not in text, path
    assert not [route for route in app.routes if "local-sign-in" in getattr(route, "path", "")]


def test_the_development_database_is_never_used() -> None:
    configured = "postgresql+psycopg://u:p@localhost:5432/fieldops"

    assert demo_database_url(configured).database == DEMO_DATABASE
    assert demo_database_url(configured, fresh=True).database == E2E_DATABASE


def test_a_database_on_another_computer_is_refused() -> None:
    with pytest.raises(SystemExit, match="only for a database on this computer"):
        demo_database_url("postgresql+psycopg://u:p@db.example.test/fieldops")


def test_how_a_person_tries_an_action_without_a_model() -> None:
    tools = {tool.name: tool for tool in CUSTOMER.tools}
    for text, expected in (
        ("/cancel_complaint We bought a new one.", {"reason": "We bought a new one."}),
        ('/submit_requested_information {"fixed": true}', {"fixed": True}),
        ("/add_complaint_note It is\nlouder.", {"text": "It is\nlouder."}),
        ("/create_complaint It is loud.", {"description": "It is loud."}),
        ("/search_customer_knowledge red light", {"query": "red light"}),
    ):
        order = read_order(text)
        assert order is not None
        arguments = json.loads(order.arguments)
        assert arguments == expected
        assert tools[order.name].checked(arguments) is not None
    for text in ("cancel_complaint now", "/get_my_complaints", "/", "Hello"):
        assert read_order(text) is None


def test_how_an_admin_tries_a_tool_without_a_model() -> None:
    tools = {tool.name: tool for tool in ADMIN.tools}
    for text, expected in (
        ("/get_operational_summary", {}),
        ('/list_overdue_complaints {"hours": 24}', {"hours": 24}),
        ("/release_technician He is ill.", {"reason": "He is ill."}),
        (
            '/record_review_decision {"reference": "FO-3", "decision": "reject", "comment": "No."}',
            {"reference": "FO-3", "decision": "reject", "comment": "No."},
        ),
    ):
        order = read_order(text, Role.ADMIN)
        assert order is not None
        arguments = json.loads(order.arguments)
        assert arguments == expected
        assert tools[order.name].checked(arguments) is not None
    # A customer has none of them, and an admin none of the customer's.
    assert read_order("/release_technician He is ill.") is None
    assert read_order("/cancel_complaint We bought a new one.", Role.ADMIN) is None
    assert read_order("/change_complaint urgent", Role.ADMIN) is None


def test_how_a_technician_tries_a_tool_without_a_model() -> None:
    tools = {tool.name: tool for tool in TECHNICIAN.tools}
    for text, expected in (
        ("/get_my_work_orders", {}),
        ('/get_my_work_orders {"which": "finished"}', {"which": "finished"}),
        ("/get_work_order_details WO-3", {"job": "WO-3"}),
        ("/search_technical_knowledge E4 on a pump", {"query": "E4 on a pump"}),
        ("/record_technician_observation It hums.", {"text": "It hums."}),
        ("/report_blocker No key.", {"text": "No key.", "reason": "other"}),
        ("/attach_evidence", {}),
        ("/submit_completion_details It works.", {"fixed_words": "It works.", "fixed": True}),
        ("/submit_requested_information I cleaned it.", {"work_done": "I cleaned it."}),
        ("/record_parts_used Seal 12 mm", {"text": "Seal 12 mm"}),
    ):
        order = read_order(text, Role.TECHNICIAN)
        assert order is not None
        arguments = json.loads(order.arguments)
        assert arguments == expected
        assert tools[order.name].checked(arguments) is not None
    assert read_order("/release_technician He is ill.", Role.TECHNICIAN) is None
