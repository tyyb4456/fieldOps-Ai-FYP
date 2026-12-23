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
    Recorded,
    clean_content,
    missing_fields,
    questions_for,
    with_answers,
    with_recorded,
)
from app.domain.work_orders.enums import CompletionOutcome, WorkUpdateType
from app.domain.work_orders.measurements import find_measurement
from app.domain.work_orders.rules import MAX_BLOCKER, check_blocker, check_update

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


def test_a_blocker_says_what_is_in_the_way() -> None:
    assert check_blocker("  No seal. ") == "No seal."
    for wrong in ("  ", "x" * (MAX_BLOCKER + 1)):
        with pytest.raises(InvalidInputError):
            check_blocker(wrong)


# --- A measurement in a sentence ------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "value", "unit", "found"),
    [
        ("The outlet has 2.50 bar.", "2.5", "bar", ("2.50", "bar")),
        ("Outlet 2,5 BAR now", "2.5", "bar", ("2.5", "BAR")),
        ("inlet 2 bar, outlet 5 bar", "5", "bar", ("5", "bar")),
        ("It is -4 \u00b0C", "-4", "\u00b0C", ("-4", "\u00b0C")),
        ("L1 230V", "230", "V", ("230", "V")),
        ("\u062f\u0628\u0627\u0624 \u06f2\u066b\u06f5 bar", "2.5", "bar", ("2.5", "bar")),
        # Another number, or a part of one.
        ("The outlet has 12.5 bar.", "2.5", "bar", None),
        ("The outlet has 2.55 bar.", "2.5", "bar", None),
        ("The outlet has 1.2.5 bar.", "2.5", "bar", None),
        ("Between 2-5 bar", "5", "bar", None),
        ("It is -4 C", "4", "C", None),
        ("Pump P5 bar", "5", "bar", None),
        # Another unit, or the unit of another number.
        ("The gap is 5 mm.", "5", "m", None),
        ("It runs 5 m/s.", "5", "m", None),
        ("The outlet has 2.5 bar.", "2.5", "psi", None),
        ("2 pumps at 5 bar", "2", "bar", None),
        ("The outlet has 2.5.", "2.5", "bar", None),
        # Not a number or not a unit.
        ("The outlet has 2.5 bar.", "", "bar", None),
        ("The outlet has 2.5 bar.", "high", "bar", None),
        ("The outlet has 2.5 bar.", "NaN", "bar", None),
        ("The outlet has 2.5 bar.", "2.5", " ", None),
    ],
)
def test_a_measurement_is_read_from_the_text(
    text: str, value: str, unit: str, found: tuple[str, str] | None
) -> None:
    measured = find_measurement(text, value, unit)

    assert (None if measured is None else (str(measured.value), measured.unit)) == found


@pytest.mark.parametrize("value", ["1200", "1.2", "1,200"])
def test_a_comma_that_can_mean_two_things_is_asked(value: str) -> None:
    with pytest.raises(InvalidInputError, match="comma"):
        find_measurement("It runs at 1,200 rpm.", value, "rpm")


# --- What the report starts with ------------------------------------------------------------


def _wrote(type_: WorkUpdateType, text: str, value: str | None = None) -> Recorded:
    return Recorded(
        update_type=type_,
        description=text,
        value=None if value is None else Decimal(value),
        unit=None if value is None else "bar",
    )


def test_a_report_starts_with_what_was_written_down() -> None:
    T = WorkUpdateType
    content = with_recorded(
        replace(COMPLETE, parts_used=("Seal",)),
        [
            _wrote(T.OBSERVATION, "It drains."),
            _wrote(T.MEASUREMENT, "Outlet", "2.50"),
            _wrote(T.MEASUREMENT, "The inlet has 3 bar", "3"),
            _wrote(T.MEASUREMENT, "Was 12.5 bar", "2.5"),
            _wrote(T.MEASUREMENT, "Was 2 bars", "2"),
            _wrote(T.WORK_PERFORMED, "Changed the seal.\n\nTested it."),
            _wrote(T.PART_USED, "Seal"),
            _wrote(T.NOTE, "Bring a ladder."),
        ],
    )

    assert content.observations == (
        "It drains.",
        "Outlet: 2.50 bar",
        "The inlet has 3 bar",
        "Was 12.5 bar: 2.5 bar",
        "Was 2 bars: 2 bar",
    )
    assert content.work_performed == ("Cleaned the line.", "Changed the seal.", "Tested it.")
    assert content.parts_used == ("Seal", "Seal")
    assert content.outcome is CompletionOutcome.FIXED
    assert content.technician_notes is None
    assert missing_fields(with_recorded(CompletionContent(), [])) == (
        missing_fields(CompletionContent())
    )
