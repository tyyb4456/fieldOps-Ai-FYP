"""Nobody can add a place for data without a decision about it (ADR 0016, Doc 11 §17)."""

import re
from pathlib import Path

import pytest
from sqlalchemy import Column, Enum, Text
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR

import app.infrastructure.database.models  # noqa: F401 - registers the tables
from app.domain.retention.data import TABLES, Holds, Rule, columns_with
from app.infrastructure.database.base import Base

_MODELS = Base.metadata.tables


def _has_text(column: Column[object]) -> bool:
    return isinstance(column.type, (Text, JSONB, TSVECTOR)) and not isinstance(column.type, Enum)


def test_every_table_is_in_the_list() -> None:
    assert set(TABLES) == set(_MODELS)


@pytest.mark.parametrize("name", sorted(_MODELS))
def test_every_column_with_text_is_in_the_list(name: str) -> None:
    with_text = {column.name for column in _MODELS[name].columns if _has_text(column)}

    assert set(TABLES[name].columns) == with_text


def test_nothing_about_people_stays_for_ever() -> None:
    """What stays says so, and has nothing of it. The open part of a request is the exception: it
    is emptied when Clerk has deleted the account."""
    personal = {table for table, _ in columns_with(Holds.WORDS, Holds.CONTACT)}
    stays = {name for name, table in TABLES.items() if table.rule in (Rule.STAYS, Rule.AUDIT)}

    assert personal & stays == {"erasures"}


def test_the_list_has_no_rule_that_nobody_uses() -> None:
    assert {table.rule for table in TABLES.values()} == set(Rule)


def test_the_document_has_the_same_tables() -> None:
    """Doc 03 §12 is for people. It names every table once."""
    text = (Path(__file__).parents[3] / ".docs/03_database_design.md").read_text(encoding="utf-8")
    part = text.split("### How long everything is kept")[1].split("\n## ")[0]
    rows = [line.split("|")[1] for line in part.splitlines() if line.startswith("| `")]
    named = re.findall(r"`(\w+)`", " ".join(rows))

    assert sorted(named) == sorted(TABLES)
