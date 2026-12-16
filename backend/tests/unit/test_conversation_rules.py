from uuid import uuid4

import pytest

from app.application.context import ActorContext
from app.application.permissions import Permission, permissions_for
from app.common.exceptions import InvalidInputError, PermissionDeniedError
from app.common.types import ActionSource, ActorType
from app.domain.complaints.enums import ComplaintStatus
from app.domain.conversations.cards import QUESTION_TITLES, status_title
from app.domain.conversations.enums import (
    ConversationPurpose,
    ConversationScope,
    RunError,
    RunStatus,
)
from app.domain.conversations.rules import (
    MAX_TITLE,
    NEW_CHAT,
    PREVIEW_LENGTH,
    SCOPES,
    check_purpose,
    check_title,
    preview,
    shown_title,
)
from app.domain.conversations.runs import ERROR_MESSAGES, RunAction, check_message, run_actions
from app.domain.information_requests.enums import InformationRequestKind
from app.domain.lifecycle import COMPLAINT_RULES, FINISHED, Operation
from app.domain.organizations.enums import Role

S = ConversationScope
P = ConversationPurpose


def test_every_role_can_open_something_and_nobody_the_knowledge_base_yet() -> None:
    assert set(SCOPES) == set(Role)
    assert all(SCOPES.values())
    assert not any(S.KNOWLEDGE in scopes for scopes in SCOPES.values())


@pytest.mark.parametrize(
    ("role", "scope", "is_intake", "expected"),
    [
        (Role.CUSTOMER, S.COMPLAINT, True, P.INTAKE),
        (Role.CUSTOMER, S.COMPLAINT, False, P.SUPPORT),
        (Role.TECHNICIAN, S.WORK_ORDER, False, P.TECHNICIAN_WORK),
        (Role.TECHNICIAN, S.GENERAL, False, None),
        (Role.ADMIN, S.COMPLAINT, False, P.REVIEW),
        (Role.ADMIN, S.GENERAL, False, None),
    ],
)
def test_the_purpose_without_one_from_the_app(
    role: Role, scope: S, is_intake: bool, expected: P | None
) -> None:
    assert check_purpose(role, scope, None, is_intake=is_intake) is expected


def test_a_purpose_must_fit() -> None:
    def check(role: Role, scope: S, purpose: P, *, is_intake: bool = False) -> P | None:
        return check_purpose(role, scope, purpose, is_intake=is_intake)

    assert check(Role.ADMIN, S.COMPLAINT, P.ASSIGNMENT_REVIEW) is P.ASSIGNMENT_REVIEW
    assert check(Role.CUSTOMER, S.COMPLAINT, P.INTAKE, is_intake=True) is P.INTAKE
    for role, scope, purpose, is_intake in (
        (Role.CUSTOMER, S.COMPLAINT, P.REVIEW, False),
        (Role.CUSTOMER, S.COMPLAINT, P.INTAKE, False),
        (Role.CUSTOMER, S.COMPLAINT, P.SUPPORT, True),
        (Role.TECHNICIAN, S.GENERAL, P.TECHNICIAN_WORK, False),
    ):
        with pytest.raises(InvalidInputError) as refused:
            check(role, scope, purpose, is_intake=is_intake)
        assert refused.value.details == {"field": "purpose"}


def test_a_title_is_one_clean_line() -> None:
    assert check_title("  The pump\n in the   cellar ") == "The pump in the cellar"
    assert check_title("x" * MAX_TITLE) == "x" * MAX_TITLE
    assert check_title(None) is None
    assert check_title(" \n ") is None
    for wrong in ("x" * (MAX_TITLE + 1), "a\x00b"):
        with pytest.raises(InvalidInputError):
            check_title(wrong)


def test_without_a_reference_the_first_message_is_the_title() -> None:
    def title(first: str | None, complaint: str | None = None) -> str:
        return shown_title(
            None, complaint_reference=complaint, work_order_reference=None, first_message=first
        )

    assert title(None) == NEW_CHAT
    assert title(" Who is\n free? ") == "Who is free?"
    assert title("x" * 60) == "x" * 60
    assert title("x" * 61) == "x" * 59 + "…"
    assert title("Who is free?", "FO-1") == "Complaint FO-1"


def test_what_can_be_done_with_the_newest_run() -> None:
    for status in RunStatus:
        expected = {
            RunStatus.QUEUED: (RunAction.CANCEL,),
            RunStatus.RUNNING: (RunAction.CANCEL,),
            RunStatus.COMPLETED: (),
        }.get(status, (RunAction.RETRY,))
        assert run_actions(status, writable=True) == expected
    # Reading only: an answer can be stopped, but nothing new starts.
    assert run_actions(RunStatus.RUNNING, writable=False) == (RunAction.CANCEL,)
    assert run_actions(RunStatus.FAILED, writable=False) == ()


def test_every_error_of_a_run_has_a_text_for_people() -> None:
    assert set(ERROR_MESSAGES) == set(RunError)


def test_a_message_keeps_its_line_breaks() -> None:
    assert check_message("  a\n\n b  ") == "a\n\n b"
    with pytest.raises(InvalidInputError, match="4,000"):
        check_message("x" * 4001)


def test_the_automatic_title() -> None:
    def title(own: str | None, complaint: str | None, job: str | None) -> str:
        return shown_title(own, complaint_reference=complaint, work_order_reference=job)

    assert title("Cellar", "FO-1", "WO-1") == "Cellar"
    assert title(None, "FO-1", "WO-1") == "Job WO-1"
    assert title(None, "FO-1", None) == "Complaint FO-1"
    assert title(None, None, None) == "New chat"


def test_a_preview_is_short_and_on_one_line() -> None:
    assert preview(None) is None
    assert preview("It\nleaks.") == "It leaks."
    assert preview("x" * PREVIEW_LENGTH) == "x" * PREVIEW_LENGTH
    long = preview("x" * (PREVIEW_LENGTH + 1))
    assert long is not None
    assert (len(long), long[-1]) == (PREVIEW_LENGTH, "…")


def test_one_role_never_gives_more_than_the_person_has() -> None:
    account = uuid4()
    both = ActorContext(
        actor_type=ActorType.USER,
        user_id=uuid4(),
        organization_id=uuid4(),
        source=ActionSource.API,
        roles=frozenset({Role.ADMIN, Role.CUSTOMER}),
        permissions=permissions_for([Role.ADMIN, Role.CUSTOMER]),
        account_ids=frozenset({account}),
    )

    customer, admin = both.in_role(Role.CUSTOMER), both.in_role(Role.ADMIN)

    assert customer.permissions == permissions_for([Role.CUSTOMER])
    assert Permission.COMPLAINT_READ_ALL not in customer.permissions
    assert customer.account_ids == {account}
    assert admin.permissions == permissions_for([Role.ADMIN])
    assert admin.account_ids == frozenset()
    assert (customer.user_id, customer.organization_id) == (both.user_id, both.organization_id)
    with pytest.raises(PermissionDeniedError):
        both.in_role(Role.TECHNICIAN)


def test_every_title_of_a_card_belongs_to_a_change_that_exists() -> None:
    possible = {
        (rule.target, operation) for rule in COMPLAINT_RULES for operation in rule.operations
    }
    told = {
        (status, operation)
        for status in ComplaintStatus
        for operation in Operation
        if status_title(status, operation) is not None
    }
    assert told <= possible
    # Every end is told, however it came.
    assert {one for one in possible if one[0] in FINISHED} <= told
    assert set(QUESTION_TITLES) == set(InformationRequestKind)
