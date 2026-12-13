"""When a report is complete, and which updates a technician may add (Doc 03 §4.10, §4.12)."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest

from app.common.exceptions import InvalidInputError
from app.domain.information_requests.fields import check_answers
from app.domain.organizations.settings import OrganizationSettings
from app.domain.work_orders.completion import (
    CORRECTION_FIELDS,
    CompletionContent,
    clean_content,
    missing_fields,
    questions_for,
    with_answers,
)
from app.domain.work_orders.enums import CompletionOutcome, WorkUpdateType
from app.domain.work_orders.rules import check_update

NOW = datetime(2026, 12, 1, tzinfo=UTC)
COMPLETE = CompletionContent(
    work_performed=("Cleaned the line.",),
    observations=("It drains.",),
    outcome=CompletionOutcome.FIXED,
)


def test_parts_and_notes_are_optional() -> None:
    assert missing_fields(COMPLETE) == ()


@pytest.mark.parametrize(
    ("changes", "missing"),
    [
        ({"work_performed": ()}, ("work_performed",)),
        ({"observations": ()}, ("observations",)),
        ({"outcome": None}, ("outcome",)),
        ({"outcome": CompletionOutcome.NOT_FIXED}, ("outcome_explanation",)),
        (
            {"outcome": CompletionOutcome.NOT_FIXED, "outcome_explanation": "No part."},
            (),
        ),
        (
            {"work_performed": (), "observations": (), "outcome": None},
            ("work_performed", "observations", "outcome"),
        ),
    ],
)
def test_what_a_report_needs(changes: dict[str, Any], missing: tuple[str, ...]) -> None:
    assert missing_fields(replace(COMPLETE, **changes)) == missing


def test_blank_text_is_no_text() -> None:
    cleaned = clean_content(
        replace(COMPLETE, work_performed=("  ", " Cleaned. "), technician_notes=" ")
    )

    assert cleaned.work_performed == ("Cleaned.",)
    assert cleaned.technician_notes is None


@pytest.mark.parametrize(
    "changes",
    [
        {"work_performed": ("x",) * 51},
        {"parts_used": ("x" * 1001,)},
        {"outcome_explanation": "x" * 4001},
    ],
)
def test_a_report_that_is_too_long_is_refused(changes: dict[str, Any]) -> None:
    with pytest.raises(InvalidInputError):
        clean_content(replace(COMPLETE, **changes))


def test_only_what_is_missing_is_asked() -> None:
    assert [spec.key for spec in questions_for(["observations"])] == ["observations"]
    # "Not fixed" also needs a reason, but nobody knows yet whether that is the answer.
    asked = questions_for(["outcome"])
    assert [(spec.key, spec.required) for spec in asked] == [
        ("outcome", True),
        ("outcome_explanation", False),
    ]


def test_answers_replace_only_what_was_asked() -> None:
    answers = check_answers(CORRECTION_FIELDS, {"work_performed": "Cleaned.\n\nTested."})

    corrected = with_answers(COMPLETE, answers)

    assert corrected == replace(COMPLETE, work_performed=("Cleaned.", "Tested."))


def test_a_report_that_becomes_fixed_loses_the_old_explanation() -> None:
    not_fixed = replace(
        COMPLETE, outcome=CompletionOutcome.NOT_FIXED, outcome_explanation="No part."
    )

    assert with_answers(not_fixed, {"outcome": "fixed"}) == COMPLETE
    assert missing_fields(with_answers(COMPLETE, {"outcome": "not_fixed"})) == (
        "outcome_explanation",
    )


def test_a_measurement_keeps_its_value_as_it_is() -> None:
    value = Decimal("280.10")

    assert check_update(WorkUpdateType.MEASUREMENT, " Pressure ", value, " psi ", NOW, now=NOW) == (
        "Pressure",
        "psi",
    )


@pytest.mark.parametrize(
    ("update_type", "description", "value", "unit", "observed_at"),
    [
        (WorkUpdateType.NOTE, "  ", None, None, None),
        (WorkUpdateType.NOTE, "x" * 4001, None, None, None),
        (WorkUpdateType.NOTE, "Hot", Decimal(3), "C", None),
        (WorkUpdateType.MEASUREMENT, "Pressure", None, "psi", None),
        (WorkUpdateType.MEASUREMENT, "Pressure", Decimal(3), " ", None),
        (WorkUpdateType.MEASUREMENT, "Pressure", Decimal("NaN"), "psi", None),
        (WorkUpdateType.MEASUREMENT, "Pressure", Decimal("1e40"), "psi", None),
        (WorkUpdateType.NOTE, "Hot", None, None, NOW + timedelta(hours=1)),
        (WorkUpdateType.NOTE, "Hot", None, None, NOW.replace(tzinfo=None)),
    ],
)
def test_unusable_updates_are_refused(
    update_type: WorkUpdateType,
    description: str,
    value: Decimal | None,
    unit: str | None,
    observed_at: datetime | None,
) -> None:
    with pytest.raises(InvalidInputError):
        check_update(update_type, description, value, unit, observed_at, now=NOW)


def test_the_time_to_confirm_comes_from_the_organization() -> None:
    assert OrganizationSettings.read({}).confirmation_days == 7
    assert OrganizationSettings.read({"confirmation_days": 3}).confirmation_days == 3
