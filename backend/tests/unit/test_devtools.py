"""The tools for developers stay away from the application and from other databases."""

from pathlib import Path

import pytest

from app.main import app
from devtools.openapi import CONTRACT, document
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
