"""Which lines of a technician's report the customer reads (ADR 0015)."""

from dataclasses import replace
from typing import Any

import pytest

from app.common.exceptions import InvalidInputError
from app.domain.work_orders.completion import CompletionContent
from app.domain.work_orders.customer_report import ReportChoices, customer_lines
from app.domain.work_orders.enums import CompletionOutcome

CONTENT = CompletionContent(
    work_performed=("Cleaned the line.", "Moved the boxes.", "Cleaned the line."),
    observations=("It drains.", "The room is dirty."),
    parts_used=("Seal 12 mm", "Tape"),
    outcome=CompletionOutcome.FIXED,
    technician_notes="The customer was rude.",
)


def test_without_choices_the_customer_reads_the_work_and_the_parts() -> None:
    lines = customer_lines(CONTENT, ReportChoices())

    assert lines.work_performed == CONTENT.work_performed
    assert lines.parts_used == CONTENT.parts_used
    assert lines.observations == ()


def test_lines_are_hidden_and_added_by_their_place() -> None:
    """Not by their text: the same line can be there twice."""
    chosen = ReportChoices(
        hidden_work=frozenset({1, 2}),
        hidden_parts=frozenset({1}),
        shown_observations=frozenset({0}),
    )

    lines = customer_lines(CONTENT, chosen)

    assert lines.work_performed == ("Cleaned the line.",)
    assert lines.parts_used == ("Seal 12 mm",)
    assert lines.observations == ("It drains.",)


@pytest.mark.parametrize(
    ("field", "chosen"),
    [
        ("hidden_work", {0, 1, 2}),  # Nothing would be left.
        ("hidden_work", {3}),
        ("hidden_work", {-1}),
        ("hidden_parts", {2}),
        ("shown_observations", {2}),
    ],
)
def test_impossible_choices_are_refused(field: str, chosen: set[int]) -> None:
    values: dict[str, Any] = {field: frozenset(chosen)}

    with pytest.raises(InvalidInputError) as refused:
        customer_lines(CONTENT, replace(ReportChoices(), **values))

    assert refused.value.details == {"field": f"customer_report.{field}"}


def test_the_same_choices_are_the_same_request() -> None:
    first = ReportChoices(hidden_work=frozenset([2, 1]))
    second = ReportChoices(hidden_work=frozenset([1, 2]))

    assert first.facts() == second.facts()
