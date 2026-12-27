"""Who hears of what, without a database (ADR 0015)."""

from app.domain.information_requests.enums import InformationRequestKind
from app.domain.notifications import rules
from app.domain.notifications.enums import NotificationType


def test_every_type_has_one_role() -> None:
    assert set(rules.ROLES) == set(NotificationType)


def test_every_question_to_a_person_notifies_them() -> None:
    assert set(rules.QUESTIONS) == set(InformationRequestKind)


def test_every_type_is_used() -> None:
    """A new type that nothing writes would be forgotten in silence."""
    written_by_name = {
        NotificationType.CANCELLATION_REFUSED,
        NotificationType.JOB_ASSIGNED,
        NotificationType.JOB_CANCELLED,
        NotificationType.JOB_TAKEN_AWAY,
        NotificationType.JOB_BLOCKED,
    }
    by_rule = {
        *(type_ for types in rules._STATUS.values() for type_ in types),
        *rules._REVIEWS.values(),
        *rules.QUESTIONS.values(),
        *rules.REMINDERS.values(),
    }
    assert by_rule | written_by_name == set(NotificationType)
    assert not by_rule & written_by_name
