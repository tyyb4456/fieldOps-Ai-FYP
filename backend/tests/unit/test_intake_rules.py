"""What may be offered for a complaint, and when an answer is complete."""

import ast
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

import app
from app.common.exceptions import InvalidInputError, MissingFieldsError
from app.domain.complaints.enums import ClosedBy, ComplaintStatus
from app.domain.complaints.rules import (
    MAX_NOTE,
    ComplaintAction,
    allowed_actions,
    check_note,
    reopen_deadline,
)
from app.domain.information_requests.enums import FieldType
from app.domain.information_requests.fields import FieldSpec, check_answers
from app.domain.lifecycle import Party
from app.domain.organizations.settings import OrganizationSettings

NOW = datetime(2026, 12, 1, tzinfo=UTC)
S = ComplaintStatus
A = ComplaintAction

BEFORE_WORK = {
    S.PENDING_ADMIN_REVIEW,
    S.AWAITING_CUSTOMER_INFO,
    S.APPROVED,
    S.INVESTIGATION_IN_PROGRESS,
    S.PENDING_ASSIGNMENT_APPROVAL,
    S.ASSIGNED,
}


def _actions(
    status: ComplaintStatus,
    party: Party = Party.CUSTOMER,
    *,
    work_started: bool = False,
    reopen_until: datetime | None = None,
) -> list[ComplaintAction]:
    return allowed_actions(
        status, party, work_started=work_started, reopen_until=reopen_until, now=NOW
    )


@pytest.mark.parametrize("status", S)
def test_what_a_customer_may_do(status: ComplaintStatus) -> None:
    """The table in Doc 03 §4.18."""
    if status in BEFORE_WORK:
        assert _actions(status) == [A.ADD_NOTE, A.ADD_FILES, A.CANCEL]
        # After a release the status goes back, but work has started (ADR 0006, decision 31).
        assert _actions(status, work_started=True) == [A.ADD_NOTE, A.ADD_FILES, A.ASK_TO_CANCEL]
    elif status in (S.IN_PROGRESS, S.AWAITING_COMPLETION_DETAILS):
        assert _actions(status) == [A.ADD_NOTE, A.ADD_FILES, A.ASK_TO_CANCEL]
    elif status is S.PENDING_REPORT_REVIEW:
        assert _actions(status) == [A.ADD_NOTE, A.ADD_FILES]
    elif status is S.AWAITING_CUSTOMER_CONFIRMATION:
        assert _actions(status) == [A.ADD_NOTE, A.ADD_FILES, A.CONFIRM_RESOLUTION]
    elif status is S.COMPLETED:
        assert _actions(status) == [A.REPORT_AGAIN]
    else:
        assert _actions(status) == []


@pytest.mark.parametrize("status", S)
def test_what_an_admin_may_do(status: ComplaintStatus) -> None:
    """Never ``cancel``: a person who is also the customer must see which one is which."""
    if status in BEFORE_WORK | {S.IN_PROGRESS, S.AWAITING_COMPLETION_DETAILS}:
        expected = [A.UPDATE, A.CANCEL_AS_ADMIN, A.MARK_DUPLICATE]
    else:
        waiting = {S.PENDING_REPORT_REVIEW, S.AWAITING_CUSTOMER_CONFIRMATION}
        expected = [A.UPDATE] if status in waiting else []

    assert _actions(status, Party.ADMIN) == expected
    assert _actions(status, Party.TECHNICIAN) == []


def test_a_completed_complaint_can_be_reopened_until_the_window_ends() -> None:
    def until(days_ago: int, closed_by: ClosedBy = ClosedBy.CUSTOMER) -> datetime | None:
        return reopen_deadline(
            S.COMPLETED, NOW - timedelta(days=days_ago), closed_by, window_days=14
        )

    assert _actions(S.COMPLETED, reopen_until=until(14)) == [A.REOPEN]
    assert _actions(S.COMPLETED, reopen_until=until(15)) == [A.REPORT_AGAIN]
    # An admin has decided that it is fixed.
    assert until(1, ClosedBy.ADMIN) is None
    assert reopen_deadline(S.CANCELLED, NOW, ClosedBy.CUSTOMER, window_days=14) is None


FIELDS = (
    FieldSpec(key="text", label="Text"),
    FieldSpec(key="count", label="Count", type=FieldType.NUMBER, required=False),
    FieldSpec(key="done", label="Done", type=FieldType.BOOLEAN, required=False),
    FieldSpec(key="pick", label="Pick", type=FieldType.CHOICE, required=False, options=("a", "b")),
)


def test_complete_answers_are_kept() -> None:
    answers = {"text": " yes ", "count": 2.5, "done": False, "pick": "b"}

    assert check_answers(FIELDS, answers) == {**answers, "text": "yes"}
    assert check_answers(FIELDS, {"text": "yes", "count": None}) == {"text": "yes"}


def test_missing_answers_are_named() -> None:
    for answers in ({}, {"text": None}, {"text": "  "}):
        with pytest.raises(MissingFieldsError) as error:
            check_answers(FIELDS, answers)
        assert error.value.details == {"missing_fields": ["text"]}


@pytest.mark.parametrize(
    "wrong",
    [
        {"text": 5},
        {"text": "x" * 4001},
        {"count": "2"},
        {"count": True},
        {"done": "yes"},
        {"pick": "c"},
        {"unknown": "x"},
    ],
)
def test_wrong_answers_are_refused(wrong: dict[str, object]) -> None:
    with pytest.raises(InvalidInputError) as error:
        check_answers(FIELDS, {"text": "yes", **wrong})
    assert error.value.details == {"fields": list(wrong)}


def test_a_note_needs_some_text() -> None:
    assert check_note("  It hums. ") == "It hums."
    for wrong in ("", "   ", "x" * (MAX_NOTE + 1)):
        with pytest.raises(InvalidInputError):
            check_note(wrong)


def test_the_reopen_window_comes_from_the_organization() -> None:
    assert OrganizationSettings.read({}).reopen_window_days == 14
    assert OrganizationSettings.read({"reopen_window_days": 30}).reopen_window_days == 30
    assert OrganizationSettings.read({"reopen_window_days": 0}).reopen_window_days == 14


def test_only_the_lifecycle_module_changes_a_status() -> None:
    """Everything else must go through it, and so through the transition policy."""
    root = Path(app.__file__).parent
    callers = set()
    for file in (root / "application").rglob("*.py"):
        for node in ast.walk(ast.parse(file.read_text(encoding="utf-8"))):
            if (
                isinstance(node, ast.Attribute)
                and node.attr in ("change_status", "change_assignment_status")
                and isinstance(node.value, ast.Attribute)
                and node.value.attr in ("lifecycle", "reviews", "work")
            ):
                callers.add(file.relative_to(root).as_posix())

    assert callers == {"application/lifecycle.py"}


def test_a_question_is_only_asked_together_with_its_card() -> None:
    root = Path(app.__file__).parent
    callers = {
        file.relative_to(root).as_posix()
        for file in (root / "application").rglob("*.py")
        if "information_requests.insert(" in file.read_text(encoding="utf-8")
    }

    assert callers == {"application/information_requests/ask.py"}
