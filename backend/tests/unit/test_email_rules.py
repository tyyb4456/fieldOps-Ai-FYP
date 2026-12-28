"""Emails about notifications, without a database (ADR 0015, Part D)."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from app.application.notifications.email_ports import EmailContext
from app.application.notifications.email_sending import AllowedAddresses
from app.application.notifications.email_texts import TEXTS, write_email
from app.domain.complaints.enums import ComplaintStatus
from app.domain.information_requests.enums import InformationRequestStatus
from app.domain.notifications.emails import (
    EMAILED,
    EmailFacts,
    problem_of,
    reason_to_skip,
    wants_email,
)
from app.domain.notifications.enums import EmailProblem, EmailSkip, NotificationType
from app.domain.notifications.rules import ROLES
from app.domain.organizations.enums import Role

N = NotificationType
NOW = datetime(2026, 3, 10, 12, tzinfo=UTC)
FORBIDDEN = ("priority", "urgent", "safety", "risk", "comment", "address")


def _context(type_: NotificationType, *, reference: str = "FO-7") -> EmailContext:
    return EmailContext(
        facts=EmailFacts(
            type=type_,
            has_access=True,
            wants_emails=True,
            complaint_status=ComplaintStatus.IN_PROGRESS,
            due_at=NOW,
        ),
        address="sara@example.test",
        role=ROLES[type_],
        reference=reference,
        complaint_id=uuid4(),
        work_order_id=uuid4(),
        review_id=None,
        time_zone="UTC",
    )


def test_every_email_has_a_text_and_no_other_has() -> None:
    assert set(TEXTS) == EMAILED


@pytest.mark.parametrize("type_", sorted(EMAILED))
def test_every_text_is_short_and_says_nothing_private(type_: NotificationType) -> None:
    context = _context(type_)
    message = write_email(context, frontend_url="https://app.example.test/")

    reference, sentence, link = message.text.strip().split("\n\n")
    assert reference == "FO-7"
    assert sentence.count(".") == 1
    assert sentence.endswith(".")
    assert "{" not in message.text
    area = f"https://app.example.test/{context.role}/"
    assert link.startswith(f"Open it here: {area}")
    assert message.subject.startswith("FO-7: ")
    assert message.html.count("<a ") == 1
    assert f'href="{area}' in message.html
    for word in (*FORBIDDEN, "sara", "@"):
        assert word not in f"{message.subject} {sentence}".lower()
    # The provider compares it when it is sent again.
    assert message == write_email(context, frontend_url="https://app.example.test/")


def test_html_is_escaped() -> None:
    message = write_email(
        _context(N.WORK_FINISHED, reference="<b>&"), frontend_url="https://app.example.test"
    )
    assert "&lt;b&gt;&amp;" in message.html
    assert "<b>" not in message.html


def test_the_day_is_the_one_of_the_organization() -> None:
    message = write_email(
        _context(N.CONFIRMATION_REMINDER), frontend_url="https://app.example.test"
    )
    assert "we close your complaint on 10 March 2026." in message.text


def test_only_the_reporter_of_the_contacts() -> None:
    for type_ in EMAILED:
        for_customer = ROLES[type_] is Role.CUSTOMER
        assert wants_email(type_, is_reporter=True, safety_risk=True)
        assert wants_email(type_, is_reporter=False, safety_risk=True) is not for_customer
    for type_ in set(N) - EMAILED:
        assert not wants_email(type_, is_reporter=True, safety_risk=True)


@pytest.mark.parametrize("type_", sorted(EMAILED))
def test_who_has_no_access_or_wants_none(type_: NotificationType) -> None:
    def skip(*, access: bool, wants: bool) -> EmailSkip | None:
        facts = EmailFacts(
            type=type_,
            has_access=access,
            wants_emails=wants,
            complaint_status=ComplaintStatus.IN_PROGRESS,
        )
        return reason_to_skip(facts, now=NOW)

    assert skip(access=False, wants=True) is EmailSkip.NO_ACCESS
    assert skip(access=True, wants=False) is EmailSkip.SWITCHED_OFF


def test_a_question_after_its_time() -> None:
    def skip(due_at: datetime | None) -> EmailSkip | None:
        facts = EmailFacts(
            type=N.CONFIRMATION_REMINDER,
            has_access=True,
            wants_emails=True,
            complaint_status=ComplaintStatus.AWAITING_CUSTOMER_CONFIRMATION,
            question_status=InformationRequestStatus.OPEN,
            due_at=due_at,
        )
        return reason_to_skip(facts, now=NOW)

    assert skip(None) is None
    assert skip(NOW + timedelta(seconds=1)) is None
    assert skip(NOW) is EmailSkip.OUTDATED


@pytest.mark.parametrize(
    ("only_to", "deployed", "address", "allowed"),
    [
        ([], False, "me@mine.test", False),
        ([], True, "me@mine.test", True),
        ([" Me@Mine.Test "], False, "ME@mine.test", True),
        (["me@mine.test"], False, "other@mine.test", False),
        # The list also counts on a server.
        (["me@mine.test"], True, "other@mine.test", False),
        (["me@example.com"], False, "me@example.com", False),
        ([], True, "me@example.com", False),
        ([], True, "me@EXAMPLE.com", False),
        ([], True, "me@mail.example.com", False),
        ([], True, "me@example.org", False),
        ([], True, "me@notexample.com", True),
    ],
)
def test_allowed_addresses(only_to: list[str], deployed: bool, address: str, allowed: bool) -> None:
    assert AllowedAddresses.of(only_to, is_deployed=deployed).allow(address) is allowed


@pytest.mark.parametrize(
    ("error_class", "may_have_arrived", "problem"),
    [
        ("service_unavailable", False, EmailProblem.SERVICE_UNAVAILABLE),
        ("service_unavailable", True, EmailProblem.UNCLEAR),
        ("no_clear_answer", True, EmailProblem.UNCLEAR),
        ("key_of_another_text", False, EmailProblem.UNCLEAR),
        ("waited_too_long", False, EmailProblem.TOO_OLD),
        ("invalid_api_key", False, EmailProblem.REFUSED),
    ],
)
def test_what_an_admin_sees(error_class: str, may_have_arrived: bool, problem: str) -> None:
    assert problem_of(error_class, may_have_arrived=may_have_arrived) is problem
