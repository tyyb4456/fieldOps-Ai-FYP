"""Every status change, allowed and refused. The tables in Doc 03 §4.6 are the source."""

import re
from collections.abc import Collection
from enum import StrEnum
from itertools import product
from typing import Any

import pytest

from app.common.exceptions import InvalidTransitionError
from app.domain.approvals.enums import ApprovalStatus, ApprovalType
from app.domain.complaints.enums import ComplaintStatus
from app.domain.lifecycle import (
    ASSIGNMENT_RULES,
    COMPLAINT_RULES,
    REVIEW_RULES,
    WORK_ORDER_RULES,
    Condition,
    Operation,
    Party,
    Rule,
    check_transition,
    is_allowed,
)
from app.domain.work_orders.enums import AssignmentStatus, WorkOrderStatus
from tests.unit.test_architecture import DOCS

# Conditions in one group exclude each other.
GROUPS = (
    (Condition.INITIAL_REVIEW, Condition.REOPEN_REVIEW),
    (Condition.OUTCOME_FIXED, Condition.OUTCOME_NOT_FIXED),
    (Condition.COMPLETION_COMPLETE, Condition.COMPLETION_INCOMPLETE),
)


def _documented(heading: str) -> list[tuple[set[str | None], set[str], str, set[str]]]:
    """(from, to, who, use cases) of each row in one table."""
    text = (DOCS / "03_database_design.md").read_text(encoding="utf-8")
    table = text.split("#### Transition policy", 1)[1].split(f"**{heading}**", 1)[1]
    table = table.strip().split("\n\n", 1)[0]
    rows = []
    for line in table.splitlines()[2:]:
        source, target, who, use_case = (cell.strip() for cell in line.strip("|").split("|"))
        sources: set[str | None] = {None} if source == "(new)" else set(_names(source))
        rows.append((sources, set(_names(target)), who, set(_names(use_case))))
    return rows


def _names(cell: str) -> list[str]:
    # Without the text in brackets: "`x` (outcome `fixed` only)" names only x.
    return re.findall(r"`([A-Za-z_]+)`", re.sub(r"\([^)]*\)", "", cell))


def _pairs(rules: Collection[Rule[Any]]) -> set[tuple[str | None, str]]:
    return {(source, rule.target) for rule in rules for source in rule.sources or {None}}


def test_the_complaint_rules_are_the_documented_ones() -> None:
    documented = {
        (source, target, use_case)
        for sources, targets, _, use_cases in _documented("Complaint")
        for source, target, use_case in product(sources, targets, use_cases)
    }
    # AcceptReport is named in the "who" column: it decides, FinalizeWorkOrder changes.
    coded = {
        (source, rule.target, operation)
        for rule in COMPLAINT_RULES
        for source, operation in product(rule.sources or {None}, rule.operations)
    }

    assert coded == documented


@pytest.mark.parametrize(
    ("heading", "rules"),
    [
        ("Work order", WORK_ORDER_RULES),
        ("Assignment", ASSIGNMENT_RULES),
        ("Review (approval request)", [r for rules in REVIEW_RULES.values() for r in rules]),
    ],
)
def test_the_other_rules_are_the_documented_ones(heading: str, rules: list[Rule[Any]]) -> None:
    documented = {
        pair
        for sources, targets, _, _ in _documented(heading)
        if "expired" not in targets  # Not used yet.
        for pair in product(sources, targets)
    }

    assert _pairs(rules) == documented


def _expected(
    rules: Collection[Rule[Any]],
    current: StrEnum | None,
    target: StrEnum,
    operation: Operation,
    party: Party,
) -> list[Rule[Any]]:
    return [
        rule
        for rule in rules
        if rule.target is target
        and operation in rule.operations
        and party in rule.parties
        and (current in rule.sources or (current is None and not rule.sources))
    ]


@pytest.mark.parametrize(
    ("statuses", "rules"),
    [
        (ComplaintStatus, COMPLAINT_RULES),
        (WorkOrderStatus, WORK_ORDER_RULES),
        (AssignmentStatus, ASSIGNMENT_RULES),
        *((ApprovalStatus, rules) for rules in REVIEW_RULES.values()),
    ],
    ids=["complaint", "work_order", "assignment", *ApprovalType],
)
def test_every_change_that_is_not_listed_is_refused(
    statuses: type[StrEnum], rules: tuple[Rule[Any], ...]
) -> None:
    """Every status, target, use case, and role. With and without the needed fact."""
    allowed = 0
    for current, target, operation, party in product((None, *statuses), statuses, Operation, Party):
        matching = _expected(rules, current, target, operation, party)
        unconditional = any(rule.condition is None for rule in matching)

        def answer(*conditions: Condition, _case: tuple[Any, ...] = (current, target)) -> bool:
            return is_allowed(
                rules,
                _case[0],
                _case[1],
                operation=operation,  # noqa: B023 - called inside the same iteration
                party=party,  # noqa: B023
                conditions=conditions,
            )

        assert answer() is unconditional
        assert answer(*Condition) is bool(matching)
        for rule in matching:
            if rule.condition is not None and not unconditional:
                others = [c for c in Condition if c is not rule.condition]
                needed = {r.condition for r in matching}
                assert answer(*(c for c in others if c not in needed)) is False
        allowed += bool(matching)
    assert allowed


def test_finished_statuses_have_no_way_out_except_reopening() -> None:
    sources = {
        (source, rule.target)
        for rule in COMPLAINT_RULES
        for source in rule.sources
        if source
        in (ComplaintStatus.REJECTED, ComplaintStatus.CANCELLED, ComplaintStatus.COMPLETED)
    }

    assert sources == {(ComplaintStatus.COMPLETED, ComplaintStatus.PENDING_ADMIN_REVIEW)}


def test_conditions_that_exclude_each_other_lead_to_different_results() -> None:
    for first, second in GROUPS:
        for rules in (COMPLAINT_RULES, WORK_ORDER_RULES, *REVIEW_RULES.values()):
            assert not {
                (source, rule.target, operation)
                for rule in rules
                if rule.condition is first
                for source, operation in product(rule.sources, rule.operations)
            } & {
                (source, rule.target, operation)
                for rule in rules
                if rule.condition is second
                for source, operation in product(rule.sources, rule.operations)
            }


def test_a_refusal_names_the_current_status() -> None:
    with pytest.raises(InvalidTransitionError) as error:
        check_transition(
            COMPLAINT_RULES,
            ComplaintStatus.REJECTED,
            ComplaintStatus.APPROVED,
            operation=Operation.APPROVE_COMPLAINT,
            party=Party.ADMIN,
        )

    assert error.value.details == {"current_status": ComplaintStatus.REJECTED}


@pytest.mark.parametrize("started", [False, True])
def test_after_a_release_the_customer_must_ask_if_work_had_started(started: bool) -> None:
    """The status is the same in both cases (ADR 0006, decision 31)."""
    conditions = () if started else (Condition.WORK_NOT_STARTED,)

    assert is_allowed(
        COMPLAINT_RULES,
        ComplaintStatus.INVESTIGATION_IN_PROGRESS,
        ComplaintStatus.CANCELLED,
        operation=Operation.CANCEL_COMPLAINT,
        party=Party.CUSTOMER,
        conditions=conditions,
    ) is (not started)
